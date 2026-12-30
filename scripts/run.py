import os, sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]; os.chdir(ROOT); sys.path.insert(0,str(ROOT))
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from backend.config import STARTUP
import uvicorn
uvicorn.run('backend.main:app',host=STARTUP.host,port=STARTUP.port,workers=1,ws_max_size=32768,ws_max_queue=8,timeout_keep_alive=10)
