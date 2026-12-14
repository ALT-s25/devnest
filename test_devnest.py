import unittest
from tempfile import TemporaryDirectory
from pathlib import Path
import app


class Tests(unittest.TestCase):
    def test_fullstack(self):
        with TemporaryDirectory() as temp:
            p = Path(temp)
            (p/"frontend").mkdir()
            (p/"frontend/package.json").write_text('{"scripts":{"dev":"vite"}}')
            (p/"backend").mkdir()
            (p/"backend/pom.xml").touch()
            result = app.inspect(p)
            self.assertEqual([t["cmd"] for t in result["tasks"]], ["npm run dev","mvn spring-boot:run"])

    def test_service_guard(self):
        with self.assertRaises(ValueError):
            app.action("service", {"name":"unrelated","op":"Stop"})

    def test_folder(self):
        with self.assertRaises(ValueError):
            app.folder("../outside")
