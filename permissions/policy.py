"""Permission policy. Decides which folders the assistant may read or write."""

from pathlib import Path


class PermissionDenied(Exception):
    pass


SENSITIVE_NAMES = {".env", "id_rsa", "id_ed25519", ".netrc"}
SENSITIVE_SUFFIXES = {".pem", ".key", ".p12", ".keychain"}
DEFAULT_BLOCKED = [
    "~/.ssh",
    "~/.gnupg",
    "~/.aws",
    "~/.config/gcloud",
    "~/Library/Keychains",
    "~/Library/Messages",
    "~/Library/Safari",
    "~/Library/Cookies",
    "~/Library/Application Support/Google/Chrome",
    "~/Library/Application Support/Firefox",
]


class Policy:
    def __init__(self, cfg: dict):
        self.mode = cfg.get("mode", "standard")  # standard or extended
        self.read_dirs = [self._abs(p) for p in cfg.get("read_dirs", [])]
        self.write_dirs = [self._abs(p) for p in cfg.get("write_dirs", [])]
        self.blocked = [self._abs(p) for p in cfg.get("blocked_dirs", DEFAULT_BLOCKED)]
        for d in self.write_dirs:
            d.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _abs(p: str) -> Path:
        return Path(p).expanduser().resolve()

    @property
    def workspace(self) -> Path:
        return self.write_dirs[0]

    @property
    def extended(self) -> bool:
        return self.mode == "extended"

    def resolve(self, p: str) -> Path:
        """Relative paths are placed inside the default project folder."""
        p = (p or "").strip()
        if not p:
            raise PermissionDenied("Empty path.")
        if not p.startswith(("/", "~")) and self.write_dirs:
            return (self.workspace / p).resolve()
        return Path(p).expanduser().resolve()

    @staticmethod
    def _inside(path: Path, dirs: list[Path]) -> bool:
        return any(path == d or path.is_relative_to(d) for d in dirs)

    def _roots_text(self, dirs: list[Path]) -> str:
        return ", ".join(str(d) for d in dirs) or "none"

    def _check_protected(self, path: Path) -> None:
        if self._inside(path, self.blocked):
            raise PermissionDenied(f"{path} is a protected location (passwords, keys or private data).")
        if path.name.lower() in SENSITIVE_NAMES or path.suffix.lower() in SENSITIVE_SUFFIXES:
            raise PermissionDenied(f"{path.name} is a protected file type.")

    def check_read(self, p: str) -> Path:
        path = self.resolve(p)
        self._check_protected(path)
        if not self._inside(path, self.read_dirs + self.write_dirs):
            raise PermissionDenied(
                f"{path} is outside the allowed folders. "
                f"Readable: {self._roots_text(self.read_dirs + self.write_dirs)}"
            )
        return path

    def check_write(self, p: str) -> Path:
        path = self.resolve(p)
        self._check_protected(path)
        if not self._inside(path, self.write_dirs):
            raise PermissionDenied(
                f"{path} is outside the approved project folders. "
                f"Writable: {self._roots_text(self.write_dirs)}"
            )
        return path

    def is_root(self, path: Path) -> bool:
        return path in self.read_dirs or path in self.write_dirs or path == Path.home()
