"""python -m birr.migrate <admin database url>"""

import sys

from .db import migrate

if __name__ == "__main__":
    done = migrate(sys.argv[1])
    print("applied " + ", ".join(done) if done else "database is up to date")
