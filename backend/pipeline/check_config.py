import os
from pathlib import Path
from dotenv import load_dotenv

_BASE = Path(__file__).parent.parent.parent
print(f"DEBUG: __file__={__file__}")
print(f"DEBUG: _BASE={_BASE.absolute()}")
print(f"DEBUG: .env exists={(_BASE / '.env').exists()}")

load_dotenv(_BASE / ".env")
print(f"DEBUG: SUPABASE_URL={os.environ.get('SUPABASE_URL')}")
