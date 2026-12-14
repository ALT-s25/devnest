import tempfile
import unittest
from pathlib import Path
from workspace import walk, progress, health, cancel


class WorkspaceTest(unittest.TestCase):
    def test_scan(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/"node_modules").mkdir()
            (root/"node_modules/package.json").write_text("{}")
            (root/"pom.xml").write_text("<project/>")
            cancel.clear()
            progress.update(results=[],dirs=0,errors=0)
            walk(root)
            self.assertEqual([r["tags"] for r in progress["results"]],[["Maven"]])

    def test_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/"package.json").write_text('{"scripts":{}}')
            (root/".env.example").touch()
            rows=health(dict(path=tmp,tasks=[dict(dir="",cmd="npm run dev")]),{"PATH":tmp})
            self.assertTrue({"环境配置","启动脚本"} <= {label for ok,label,_ in rows if not ok})
