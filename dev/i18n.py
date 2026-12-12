#!/usr/bin/env python3
"""
Translation helper for the strings this fork adds on top of osTicket.

  dev/i18n.py check   list texts in our custom files that have no Greek translation
  dev/i18n.py list    print every translatable text found in our custom files (JSON)

Translations live in languages/custom/el.json ({"English text": "Greek text"}; plural
forms are joined with a NUL character, written \\u0000 in JSON). `dev/i18n.sh build`
merges them into languages/el.phar.
"""
import json, os, re, subprocess, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UP = os.path.join(ROOT, 'osTicket', 'upload')
# Files added or heavily changed by this fork. Add new ones here.
FILES = """
include/class.issue.php include/class.dashstats.php include/class.updatecheck.php
include/client/status.inc.php include/client/header.inc.php
include/staff/issues.inc.php include/staff/dashboard.inc.php include/staff/profile.inc.php
include/staff/update-dialog.inc.php include/staff/header.inc.php include/staff/settings-system.inc.php
include/staff/templates/navigation.tmpl.php include/staff/templates/subnav-icons.php include/staff/templates/thread-entries.tmpl.php include/staff/templates/queue-views-panel.tmpl.php include/staff/templates/queue-tickets.tmpl.php
include/class.nav.php include/class.cron.php include/staff/footer.inc.php include/client/footer.inc.php
status.php scp/issues.php scp/updates.php scp/dashboard.php include/staff/settings-pages.inc.php include/staff/system.inc.php
""".split()

# Texts that come from data and are translated when shown (channel names on the dashboard)
EXTRA = ['Email', 'PHP curl is not available', 'No response', 'No release has been published yet',
         'Unexpected answer', 'GitHub answered HTTP %d']

STR = r"""('(?:[^'\\]|\\.)*'|"(?:[^"\\$]|\\.)*")"""
CALL = re.compile(r"\b(__|_N)\(\s*" + STR + r"(?:\s*,\s*" + STR + r")?")

def unq(s):
    q, body = s[0], s[1:-1]
    if q == "'":
        return body.replace("\\'", "'").replace("\\\\", "\\")
    return bytes(body, 'utf-8').decode('unicode_escape').encode('latin-1').decode('utf-8')

def found():
    out = {}
    for f in FILES:
        p = os.path.join(UP, f)
        if not os.path.exists(p):
            continue
        src = open(p, encoding='utf-8').read()
        for m in CALL.finditer(src):
            if m.group(1) == '_N' and m.group(3):
                key = unq(m.group(2)) + '\0' + unq(m.group(3))
            else:
                key = unq(m.group(2))
            out.setdefault(key, set()).add(f)
    for t in EXTRA:
        out.setdefault(t, set()).add('(data)')
    # labels kept in arrays and translated when shown: static $stages / $severities / $states
    p = os.path.join(UP, 'include/class.issue.php')
    src = open(p, encoding='utf-8').read()
    for blk in re.finditer(r"static \$(?:stages|severities|states) = array\((.*?)\);", src, re.S):
        for m in re.finditer(r"=>\s*'((?:[^'\\]|\\.)*)'", blk.group(1)):
            out.setdefault(m.group(1).replace("\\'", "'"), set()).add('include/class.issue.php')
    return out

def base_keys(lang='el'):
    """Keys already in the official pack (read through PHP in the web container)."""
    phar = os.path.join(ROOT, 'languages', lang + '.phar')
    web = os.environ.get('WEB_CONTAINER', 'osticket-web')
    subprocess.run(['docker', 'cp', phar, web + ':/tmp/i18n-base.phar'], check=True, capture_output=True)
    r = subprocess.run(['docker', 'exec', web, 'php', '-r',
        'echo json_encode(array_keys(include "phar:///tmp/i18n-base.phar/LC_MESSAGES/messages.mo.php"));'],
        check=True, capture_output=True, text=True)
    return set(json.loads(r.stdout))

def custom(lang='el'):
    p = os.path.join(ROOT, 'languages', 'custom', lang + '.json')
    return json.load(open(p, encoding='utf-8')) if os.path.exists(p) else {}

if __name__ == '__main__':
    cmd = sys.argv[1] if len(sys.argv) > 1 else 'check'
    strs = found()
    if cmd == 'list':
        print(json.dumps({k: sorted(v) for k, v in sorted(strs.items())}, ensure_ascii=False, indent=1))
    elif cmd == 'check':
        base = base_keys()
        have = base | set(custom())
        notbuilt = sorted(k for k in custom() if k not in base)
        for k in notbuilt:
            print('NOTBUILT  ' + k.replace('\0', ' | ') + '   (in el.json but not in languages/el.phar: run dev/i18n.sh build)')
        missing = sorted(k for k in strs if k not in have)
        stale = sorted(k for k in custom() if k not in strs)
        ph = lambda t: sorted(re.findall(r'%(?:\d+\$)?[sd]', t))
        bad = []
        for k, v in custom().items():
            ks, vs = k.split('\0'), v.split('\0')
            if len(vs) != len(ks) or any(ph(a) != ph(b) for a, b in zip(ks, vs)):
                bad.append(k)
        for k in bad:
            print('BADFORMAT  ' + k.replace('\0', ' | ') + '   (placeholders or plural forms differ)')
        for k in missing:
            print('MISSING  ' + k.replace('\0', ' | ') + '   [' + ', '.join(sorted(strs[k])) + ']')
        for k in stale:
            print('UNUSED   ' + k.replace('\0', ' | '))
        print('%d texts found, %d without a Greek translation, %d unused translations, %d with mismatched placeholders, %d not yet built into the pack' % (len(strs), len(missing), len(stale), len(bad), len(notbuilt)))
        sys.exit(1 if (missing or bad or (notbuilt and '--pre-build' not in sys.argv)) else 0)
    else:
        print(__doc__); sys.exit(2)
