import os
from supabase import create_client
from dotenv import load_dotenv

load_dotenv()

url = os.environ.get("SUPABASE_URL")
key = os.environ.get("SUPABASE_KEY")

if not url or not key:
    print("Missing env")
    exit(1)

client = create_client(url, key)

try:
    res = client.table("danger_detections").select("*, patients(name)").order("fall_time", desc=True).limit(5).execute()
    print("Recent Detections:")
    for row in res.data:
        print(f"ID: {row.get('id')}, Time: {row.get('fall_time')}, Camera: {row.get('camera_no')}, Patient: {row.get('patients', {}).get('name') if row.get('patients') else 'N/A'}")
except Exception as e:
    print(f"Query failed: {e}")
