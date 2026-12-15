"""The people of the albums: writers, artists and the rest.

A part of :class:`~bdnex.library.database.Library` (the only class that uses it)."""

from __future__ import annotations

from typing import Any

class PeopleStore:
    """The people of the albums: writers, artists and the rest."""

    # ---------------------------------------------------------------- people
    def merge_people(self, keep_id: int, other_ids: list[int]) -> dict[str, int]:
        """Make the people ``other_ids`` the person ``keep_id``: their credits (in every album and role) become his, the name of each is remembered
        as another spelling of him (a later import of that spelling credits him), and they are removed. ``{"merged": people, "credits": rows moved}``."""
        others = sorted({int(i) for i in other_ids} - {int(keep_id)})
        keep = self.conn.execute("SELECT id, name FROM people WHERE id = ?", (keep_id,)).fetchone()
        if keep is None:
            raise LookupError(f"no person {keep_id}")
        moved = 0
        with self.conn:
            for other_id in others:
                other = self.conn.execute("SELECT id, name FROM people WHERE id = ?", (other_id,)).fetchone()
                if other is None:
                    raise LookupError(f"no person {other_id}")
                moved += self.conn.execute("UPDATE OR IGNORE album_credits SET person_id = ? WHERE person_id = ?", (keep["id"], other_id)).rowcount
                self.conn.execute("DELETE FROM album_credits WHERE person_id = ?", (other_id,))  # (the credits he already had: the same album and role twice)
                self.conn.execute("UPDATE OR REPLACE person_aliases SET person_id = ? WHERE person_id = ?", (keep["id"], other_id))
                self.conn.execute("UPDATE OR IGNORE person_splits SET person_id = ? WHERE person_id = ?", (keep["id"], other_id))
                self.conn.execute("DELETE FROM person_splits WHERE person_id = ?", (other_id,))
                self.conn.execute("INSERT OR REPLACE INTO person_aliases(alias, person_id) VALUES (?, ?)", (other["name"], keep["id"]))
                self.conn.execute("UPDATE people SET bedetheque_id = (SELECT bedetheque_id FROM people WHERE id = ?) WHERE id = ? AND bedetheque_id IS NULL",
                                  (other_id, keep["id"]))  # (the merged person's id, when the kept one had none)
                self.conn.execute("DELETE FROM people WHERE id = ?", (other_id,))
            self.conn.execute("DELETE FROM person_aliases WHERE alias = ?", (keep["name"],))  # (his own name needs no alias)
        return {"merged": len(others), "credits": moved}

    def split_person(self, person_id: int, names: list[str]) -> dict[str, Any]:
        """Make one person, who is really several, those people: every credit of his (each album and role) goes to each of ``names`` (a name that is
        already someone's is that person, else a new one), he is removed, and his name is remembered as standing for all of them, so a later import
        or edit that finds it credits them all. ``{"people": [{"id", "name"}], "credits": albums-and-roles that were his}``."""
        wanted: list[str] = []
        for name in names:
            name = " ".join(str(name).split())
            if name and name.casefold() not in {w.casefold() for w in wanted}:
                wanted.append(name)
        if len(wanted) < 2:
            raise ValueError("a split needs at least two different names")
        person = self.conn.execute("SELECT id, name FROM people WHERE id = ?", (person_id,)).fetchone()
        if person is None:
            raise LookupError(f"no person {person_id}")
        with self.conn:
            ids = []
            for name in wanted:
                row = self.conn.execute("SELECT id FROM people WHERE name = ?", (name,)).fetchone()
                found = row["id"] if row else self._get_or_create("people", name)
                if found == person_id:
                    raise ValueError(f"“{name}” is the person being split: give the names they really are")
                ids.append(found)
            credits = self.conn.execute("SELECT album_id, role FROM album_credits WHERE person_id = ?", (person_id,)).fetchall()
            for credit in credits:
                for new_id in ids:
                    self.conn.execute("INSERT OR IGNORE INTO album_credits(album_id, person_id, role) VALUES (?, ?, ?)", (credit["album_id"], new_id, credit["role"]))
            self.conn.execute("DELETE FROM album_credits WHERE person_id = ?", (person_id,))
            old_names = ([r["alias"] for r in self.conn.execute("SELECT alias FROM person_aliases WHERE person_id = ?", (person_id,))]
                          + [r["alias"] for r in self.conn.execute("SELECT alias FROM person_splits WHERE person_id = ?", (person_id,))] + [person["name"]])
            self.conn.execute("DELETE FROM person_aliases WHERE person_id = ?", (person_id,))  # (the spellings that were his now stand for all of them)
            for old in old_names:
                for new_id in ids:
                    self.conn.execute("INSERT OR IGNORE INTO person_splits(alias, person_id) VALUES (?, ?)", (old, new_id))
            self.conn.execute("DELETE FROM person_splits WHERE person_id = ?", (person_id,))
            self.conn.execute("DELETE FROM people WHERE id = ?", (person_id,))
        return {"people": [{"id": i, "name": n} for i, n in zip(ids, wanted)], "credits": len(credits)}

    def looks_joined(self, name: str) -> list[str]:
        """The names a typed name probably is, when it is two people written with a comma: ``Moebius, Giraud`` is not anyone's (and not a spelling that
        was merged or split) but each of its parts is, so ``["Moebius", "Giraud"]``; ``[]`` for a name that is someone's, or whose parts are not all people
        (``Roca, Paco`` is one: ``Roca`` and ``Paco`` are not both there)."""
        name = " ".join(str(name).split())
        if "," not in name or self.conn.execute("SELECT 1 FROM people WHERE name = ? UNION SELECT 1 FROM person_aliases WHERE alias = ? UNION SELECT 1 FROM person_splits WHERE alias = ?",
                                                 (name, name, name)).fetchone():
            return []
        parts = [part.strip() for part in name.split(",")]
        if len(parts) < 2 or not all(parts):
            return []
        known = [self.conn.execute("SELECT name FROM people WHERE name = ? UNION SELECT p.name FROM person_aliases a JOIN people p ON p.id = a.person_id WHERE a.alias = ?", (part, part)).fetchone()
                 for part in parts]
        return [row["name"] for row in known] if all(known) else []

    def rename_person(self, person_id: int, name: str) -> dict[str, Any]:
        """Give the person another name. The old name is remembered as another spelling. When the new name already belongs to someone else, the two
        become one person (under that name): ``{"id": who he is now, "name": his name, "merged": bool}``."""
        name = " ".join(str(name).split())
        if not name:
            raise ValueError("a name cannot be empty")
        person = self.conn.execute("SELECT id, name FROM people WHERE id = ?", (person_id,)).fetchone()
        if person is None:
            raise LookupError(f"no person {person_id}")
        if person["name"] == name:
            return {"id": person["id"], "name": name, "merged": False}
        same = self.conn.execute("SELECT id FROM people WHERE name = ? AND id != ?", (name, person_id)).fetchone()
        if same:
            self.merge_people(same["id"], [person_id])
            return {"id": same["id"], "name": name, "merged": True}
        with self.conn:
            self.conn.execute("UPDATE people SET name = ? WHERE id = ?", (name, person_id))
            self.conn.execute("DELETE FROM person_aliases WHERE alias = ?", (name,))
            self.conn.execute("INSERT OR REPLACE INTO person_aliases(alias, person_id) VALUES (?, ?)", (person["name"], person_id))
        return {"id": person_id, "name": name, "merged": False}
