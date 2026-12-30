"""工具函数测试"""
import os
import tempfile
import unittest

from kylin_optimizer.utils import (
    copy_file,
    ensure_dir,
    file_exists,
    json_dumps_pretty,
    load_json,
    parse_size_to_bytes,
    read_file,
    read_key_from_file,
    run_cmd,
    save_json,
    sha256_content,
    sha256_file,
    write_file,
)


class TestSha256(unittest.TestCase):
    def test_sha256_file(self):
        with tempfile.NamedTemporaryFile(mode='w', delete=False) as f:
            f.write("hello world")
            path = f.name
        try:
            result = sha256_file(path)
            self.assertEqual(len(result), 64)
            self.assertEqual(result, sha256_content("hello world"))
        finally:
            os.unlink(path)

    def test_sha256_file_not_found(self):
        self.assertEqual(sha256_file("/nonexistent/path"), "")

    def test_sha256_content(self):
        result = sha256_content("test")
        self.assertEqual(len(result), 64)


class TestFileOps(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmpdir)

    def test_write_and_read(self):
        path = os.path.join(self.tmpdir, "test.txt")
        self.assertTrue(write_file(path, "hello"))
        self.assertEqual(read_file(path), "hello")

    def test_file_exists(self):
        path = os.path.join(self.tmpdir, "test.txt")
        self.assertFalse(file_exists(path))
        write_file(path, "test")
        self.assertTrue(file_exists(path))

    def test_copy_file(self):
        src = os.path.join(self.tmpdir, "src.txt")
        dst = os.path.join(self.tmpdir, "dst.txt")
        write_file(src, "content")
        self.assertTrue(copy_file(src, dst))
        self.assertEqual(read_file(dst), "content")

    def test_ensure_dir(self):
        path = os.path.join(self.tmpdir, "sub", "dir")
        self.assertTrue(ensure_dir(path))
        self.assertTrue(os.path.isdir(path))


class TestRunCmd(unittest.TestCase):
    def test_echo(self):
        code, out, _err = run_cmd(["echo", "hello"])
        self.assertEqual(code, 0)
        self.assertEqual(out, "hello")

    def test_not_found(self):
        code, _out, _err = run_cmd(["nonexistent_command_xyz"])
        self.assertEqual(code, 127)


class TestParseSize(unittest.TestCase):
    def test_parse_gb(self):
        self.assertEqual(parse_size_to_bytes("1G"), 1024**3)

    def test_parse_mb(self):
        self.assertEqual(parse_size_to_bytes("500M"), 500 * 1024**2)

    def test_parse_kb(self):
        self.assertEqual(parse_size_to_bytes("10K"), 10240)


class TestJsonOps(unittest.TestCase):
    def test_save_and_load(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "test.json")
            data = {"key": "value", "num": 42}
            self.assertTrue(save_json(path, data))
            loaded = load_json(path)
            self.assertEqual(loaded, data)

    def test_load_not_found(self):
        self.assertIsNone(load_json("/nonexistent/file.json"))

    def test_json_dumps_pretty(self):
        result = json_dumps_pretty({"b": 2, "a": 1})
        self.assertIn('"a"', result)
        self.assertIn('"b"', result)


class TestReadKeyFromFile(unittest.TestCase):
    def test_read_key(self):
        with tempfile.NamedTemporaryFile(mode='w', delete=False, suffix='.conf') as f:
            f.write("[Section1]\nkey1=value1\nkey2=value2\n")
            path = f.name
        try:
            self.assertEqual(read_key_from_file(path, "key1", "Section1"), "value1")
            self.assertEqual(read_key_from_file(path, "key2", "Section1"), "value2")
            self.assertIsNone(read_key_from_file(path, "key3", "Section1"))
        finally:
            os.unlink(path)


if __name__ == "__main__":
    unittest.main()