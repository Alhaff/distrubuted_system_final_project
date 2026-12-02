import pathlib
import sys

# common/booking_pb2.py лежить у корені репозиторію (в образі /srv/common)
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[3]))
