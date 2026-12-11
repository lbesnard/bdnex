"""What bdnex says about a file that is not a comic."""
import pytest


@pytest.mark.parametrize("start", [b'<h1 style="color:#A00000">Error</h1>', b"<br />\n<b>Fatal error</b>: Allowed memory exhausted", b"<!DOCTYPE html><html>"])
def test_a_file_that_starts_with_a_servers_error_message_is_called_a_failed_download(tmp_path, start):
    """As big as the comic should be, and the message said nothing about why: the first bytes do."""
    from bdnex.library.scan import not_a_comic

    path = tmp_path / "Aspirine T03.cbz"
    path.write_bytes(start + b"\x07" * 5000)
    assert "a download that failed" in not_a_comic(path) and not_a_comic(path).startswith("not a CBZ, CBR or PDF file")


def test_an_error_message_in_front_of_a_whole_zip_is_told_apart(tmp_path):
    import io
    import zipfile

    from bdnex.library.scan import not_a_comic

    inside = io.BytesIO()
    with zipfile.ZipFile(inside, "w") as zf:
        zf.writestr("001.jpg", b"page")
    path = tmp_path / "behind.cbz"
    path.write_bytes(b"<h1>Error</h1>" + inside.getvalue())
    assert "a ZIP archive with a web error message in front of it" in not_a_comic(path)
