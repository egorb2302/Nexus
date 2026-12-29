from pathlib import Path
from tempfile import TemporaryDirectory

from nexus import local_files


def main() -> None:
    with TemporaryDirectory() as temp:
        base = Path(temp)
        root = base / "permitted"
        root.mkdir()
        local_files.ROOT = str(root)
        (base / "outside.md").write_text("outside")
        (root / "inside.md").write_text("inside")
        assert local_files.read_file("inside.md") == "inside"
        (root / "link.md").symlink_to(base / "outside.md")
        (root / "nested").symlink_to(base, target_is_directory=True)
        (root / "alias.md").hardlink_to(base / "outside.md")
        (root / "oversize.md").write_bytes(b"x" * (local_files.MAX_FILE + 1))
        for path in ["link.md", "nested/outside.md", "alias.md", "../outside.md", "oversize.md"]:
            try:
                local_files.read_file(path)
            except OSError, local_files.SourceFault:
                continue
            raise AssertionError("Unexpected access")
    print("Blocked file link, directory link, hard link, traversal and oversized file.")


if __name__ == "__main__":
    main()
