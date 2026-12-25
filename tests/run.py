"""runtime\\python.exe tests\\run.py   - checks the logic of JARVIS without sound, screen or internet."""
import sys
import unittest
from pathlib import Path

here = Path(__file__).resolve().parent
sys.path[:0] = [str(here), str(here.parent / "app")]
if __name__ == "__main__":
    ok = unittest.TextTestRunner(verbosity=1).run(unittest.defaultTestLoader.discover(str(here), "test_*.py")).wasSuccessful()
    sys.exit(0 if ok else 1)
