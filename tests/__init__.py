import os

os.environ.setdefault("RELEVO_SECRETS", "file")   # tests never write to the real credential vault
