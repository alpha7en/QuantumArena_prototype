"""bank/tools/verify.py на ядре judge2: подмена модуля sakit на judge2.kit без правок задач.

    python -m judge2.bench.verify_v2 [часть имени задачи ...]
"""
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "bank", "tools"))

from judge2 import kit  # noqa: E402

sys.modules["sakit"] = kit
import verify  # noqa: E402

verify.sakit = kit

if __name__ == "__main__":
    t = time.perf_counter()
    try:
        verify.main()
    finally:
        print(f"время: {time.perf_counter() - t:.2f} s", file=sys.stderr)
