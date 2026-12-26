"""Save a full copy of your database in one file.

Put this file next to manage.py and run:   python backup_database.py
It reads the connection from your own settings, only reads the database and
never changes it. The copy is saved in the "backups" folder.
"""
import gzip
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime
from glob import glob
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")


def find_mysqldump():
    found = shutil.which("mysqldump")
    if found:
        return found
    for place in (r"C:\Program Files\MySQL\*\bin\mysqldump.exe", r"C:\Program Files (x86)\MySQL\*\bin\mysqldump.exe",
                  r"C:\xampp\mysql\bin\mysqldump.exe", r"C:\laragon\bin\mysql\*\bin\mysqldump.exe",
                  r"C:\wamp64\bin\mysql\*\bin\mysqldump.exe", "/usr/local/mysql/bin/mysqldump",
                  "/opt/homebrew/bin/mysqldump", "/opt/homebrew/opt/mysql-client/bin/mysqldump"):
        match = sorted(glob(place))
        if match:
            return match[-1]
    sys.exit("mysqldump was not found. It is installed together with MySQL. Add its folder to PATH and run again.")


def extra_options(tool):
    """Newer mysqldump asks older servers for things they do not have."""
    text = subprocess.run([tool, "--help"], capture_output=True, text=True, errors="replace").stdout
    return [option for name, option in (("column-statistics", "--column-statistics=0"),
                                        ("set-gtid-purged", "--set-gtid-purged=OFF")) if name in text]


def quote(value):
    return '"' + str(value).replace("\\", "\\\\").replace('"', '\\"') + '"'


def main():
    from django.conf import settings
    db = settings.DATABASES["default"]
    tool = find_mysqldump()
    folder = ROOT / "backups"
    folder.mkdir(exist_ok=True)
    target = folder / f"{db['NAME']}_{datetime.now():%Y-%m-%d_%H%M%S}.sql.gz"
    # The password goes through a private temporary file, never the command line.
    handle, secret = tempfile.mkstemp(suffix=".cnf")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as f:
            f.write(f"[client]\nuser={quote(db['USER'])}\npassword={quote(db['PASSWORD'])}\n"
                    f"host={quote(db.get('HOST') or '127.0.0.1')}\nport={db.get('PORT') or 3306}\n")
        command = [tool, f"--defaults-extra-file={secret}", "--single-transaction", "--quick", "--routines", "--triggers",
                   "--hex-blob", "--no-tablespaces", "--default-character-set=utf8mb4", *extra_options(tool), db["NAME"]]
        print(f"Reading {db['NAME']} from {db.get('HOST')}:{db.get('PORT')} (nothing is changed there) ...")
        with tempfile.TemporaryFile() as errors:
            process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=errors)
            tail = b""
            with gzip.open(target, "wb", compresslevel=6) as out:
                while chunk := process.stdout.read(1 << 20):
                    out.write(chunk)
                    tail = (tail + chunk)[-300:]
            code = process.wait()
            errors.seek(0)
            message = errors.read().decode(errors="replace").strip()
        if code or b"Dump completed" not in tail:
            target.unlink(missing_ok=True)
            hint = "\nIs the SSH terminal still open, and is PORT in settings.py the same as in the ssh command?" if "connect" in message.lower() else ""
            sys.exit("The backup FAILED and no file was kept.\n" + message + hint)
    finally:
        os.unlink(secret)
    print(f"Done: {target}\nSize: {target.stat().st_size / 1048576:.1f} MB\nCopy this file to another disk or Google Drive too.")


if __name__ == "__main__":
    main()
