# test_ddb.py
import dolphindb as ddb
import os
from dotenv import load_dotenv

# 加载环境变量
load_dotenv()

DDB_HOST = os.getenv("DDB_HOST", "localhost")
DDB_PORT = int(os.getenv("DDB_PORT", "8848"))
DDB_USER = os.getenv("DDB_USER", "admin")
DDB_PASSWORD = os.getenv("DDB_PASSWORD", "123456")

conn = ddb.session()
try:
    print(f"Connecting to DolphinDB at {DDB_HOST}:{DDB_PORT}...")
    conn.connect(DDB_HOST, DDB_PORT, DDB_USER, DDB_PASSWORD)
    print("✅ Connected!")
    result = conn.run("1+1")
    print(f"✅ Test result: {result}")
except Exception as e:
    print(f"❌ Failed: {e}")
    import traceback
    traceback.print_exc()
finally:
    conn.close()