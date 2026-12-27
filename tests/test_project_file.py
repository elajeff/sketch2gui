import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from sketch2gui.models import DesignDocument, Stroke
from sketch2gui.project_file import read_project, write_project


class ProjectFileTests(unittest.TestCase):
    def test_project_at_the_size_limit_can_be_reopened(self):
        document = DesignDocument(strokes=[Stroke([(i, i) for i in range(50)])])
        limit = len(json.dumps(document.to_dict(), indent=2))
        with TemporaryDirectory() as folder, patch("sketch2gui.project_file.MAX_PROJECT_FILE_BYTES", limit):
            path = Path(folder) / "project.json"
            write_project(path, document)
            self.assertEqual(read_project(path), document)


if __name__ == "__main__":
    unittest.main()
