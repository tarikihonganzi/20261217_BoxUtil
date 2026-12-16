import os
import sys

# src layout のパッケージを、インストールせずに import できるようにする
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
