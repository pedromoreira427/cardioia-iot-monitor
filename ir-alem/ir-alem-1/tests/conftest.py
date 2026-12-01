import sys
from pathlib import Path

# Permite "import api", "import risco" etc. rodando o pytest da pasta ir-alem-1
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
