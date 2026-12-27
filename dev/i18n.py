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
include/client/header.inc.php include/client/footer.inc.php
client-api.php include/client/shell.inc.php
include/client/api/kb.php include/client/api/tickets.php include/client/api/account.php include/client/api/status.php

scp/app-settings.php scp/app-queue.php scp/app-upgrade.php scp/app-audit.php scp/app-assets.php
include/staff/templates/thread-entries.tmpl.php
include/class.nav.php include/class.cron.php
include/class.api.php scp/app-api.php status.php scp/issues.php scp/dashboard.php scp/app-system.php
""".split()

# Texts that come from data and are translated when shown (channel names on the dashboard)
EXTRA = ['Email', 'PHP curl is not available', 'No response', 'No release has been published yet',
         'Unexpected answer', 'GitHub answered HTTP %d',
         # the API key screens (scp/app-manage.php is not scanned as a whole)
         'More addresses', 'One address or range (such as 10.0.0.0/24) per line; the key also works from these', 'Expires',
         'Works until the end of this day; leave empty for no end', 'Only these help topics', 'Only these departments',
         'Tickets from this key may only use the ticked topics; tick none for any', 'Tickets from this key may only go to the ticked departments; tick none for any',
         'Use', 'Key', 'Limits', 'Notes', 'The address the requests come from; 0.0.0.0 allows any address', 'Only the start of the key is kept; the full key was shown once when it was made', 'Permissions', 'Requests per minute', 'Over this many requests in a minute the key gets "too many requests" until the next minute; leave empty for no limit', 'Can read tickets and their attachments', 'Can assign tickets to agents',
         'Can read help topics, departments, teams and lists', 'Can manage filters and list items', 'Never used', '%1$s from %2$s, %3$d requests in all', 'Last used', 'Never', 'Expired']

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
    # the React screens: every t('...') text in frontend/src (translated by the server, r=strings)
    fe = os.path.join(ROOT, 'frontend', 'src')
    if os.path.isdir(fe):
        for name in sorted(os.listdir(fe)):
            if not name.endswith(('.ts', '.tsx')) or name == 'i18n.ts':
                continue
            src = open(os.path.join(fe, name), encoding='utf-8').read()
            for m in re.finditer(r"\bt\(\s*" + STR, src):
                out.setdefault(unq(m.group(1)), set()).add('frontend/src/' + name)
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
    with open(phar, 'rb') as fh:
        subprocess.run(['docker', 'exec', '-i', web, 'sh', '-c', 'cat > /tmp/i18n-base.phar'], stdin=fh, check=True, capture_output=True)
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
