import shutil
from pathlib import Path
from uuid import UUID


class JobStorage:
    def __init__(self, root: Path):
        self.root = root
        root.mkdir(parents=True, exist_ok=True)

    def job_dir(self, job_id: str) -> Path:
        # Storage keys must be generated UUIDs; never use uploaded filenames as paths.
        return self.root / str(UUID(job_id))

    def create(self, job_id: str) -> Path:
        directory = self.job_dir(job_id)
        for child in ("uploads", "outputs", "archives"):
            (directory / child).mkdir(parents=True, exist_ok=True)
        return directory

    def delete(self, job_id: str):
        directory = self.job_dir(job_id)
        if directory.exists():
            shutil.rmtree(directory)
