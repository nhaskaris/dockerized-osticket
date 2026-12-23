"""Turns the raw dump of dev/seed.sh into the seed: no table prefix, no password, no date or mark of the machine it was
made on. `manage.py install` writes schema_signature itself, last, to mark an install as finished."""

import re
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

path = Path(sys.argv[1])
text = path.read_text(encoding="utf-8")
text = re.sub(r"`ost_", "`%TABLE_PREFIX%", text)
text = re.sub(r"\$2[aby]\$\d\d\$[./A-Za-z0-9]{53}", "", text)
text = "\n".join(line for line in text.split("\n") if not re.match(r"/\*![0-9]+ SET ", line))
text = re.sub(r" AUTO_INCREMENT=\d+", "", text)
# one row of the config table's single INSERT line
text, removed = re.subn(r"\(\d+,'core','schema_signature','[0-9a-f]{32}','[^']*'\),?", "", text)
assert removed == 1, "the schema signature was not found"
text = text.replace(",;\n", ";\n")
today = datetime.now(UTC)
days = "|".join((today + timedelta(days=d)).strftime("%Y-%m-%d") for d in (-1, 0))
text = re.sub(rf"'(?:{days}) \d\d:\d\d:\d\d'", "NOW()", text)
path.write_text(text.rstrip("\n") + "\n", encoding="utf-8")
