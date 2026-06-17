import os
from supabase import create_client

url = os.environ.get("SUPABASE_URL")
key = os.environ.get("SUPABASE_KEY")

if not url or not key:
    try:
        with open(".env", "r") as f:
            for line in f:
                if line.startswith("SUPABASE_URL="):
                    url = line.split("=")[1].strip().strip('"')
                if line.startswith("SUPABASE_KEY="):
                    key = line.split("=")[1].strip().strip('"')
    except: pass

supabase = create_client(url, key)

# We can't run raw SQL easily, but we can try to guess more.
# Let's try to update to '확인' again but with DIFFERENT case or spaces? 
# No, PostgreSQL is case sensitive for strings.
