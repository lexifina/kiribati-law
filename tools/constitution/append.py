"""Rebuilds constitution/: the Constitution of Kiribati as made in 1979, then as amended by each Constitution
(Amendment) Act, one version per Act.

Run from the repository root with standard-library Python 3.9 or later:

    python tools/constitution/append.py --src DIR            # write the text in force now into constitution/
    python tools/constitution/append.py --src DIR --check    # compare constitution/ in HEAD with the rebuilt text
    python tools/constitution/append.py --src DIR --commit   # make one commit per version on HEAD, oldest first

What it does:

1. Base text. The Constitution is the Schedule to the Kiribati Independence Order 1979 (SI 1979/719). Its official
   text is read from legislation.gov.uk's XML of the Order as made (data.xml), downloaded into DIR if it is not
   there. Ten slips in that XML (FIXES) were each checked against the printed Order (uksi_19790719_en.pdf, same
   site) and are corrected. Schedule 1, the oaths, is only an image in the XML; its text (OATHS) is transcribed from
   the printed Order, page 1742, and checked word for word against PacLII's consolidated text (COK257, the Laws of
   Kiribati Revised Edition 1980).
2. Amendments. PacLII's consolidation is the unamended 1980 Revised Edition, so the four Constitution (Amendment)
   Acts in PacLII's Kiribati Sessional Legislation are applied in order (VERSIONS): 1995 (No. 1), 2013 (No. 8),
   2016 (No. 4) and 2018 (No. 9). Each Act's PacLII page is read through the Internet Archive (paclii.org itself
   answers scripts with a challenge page) and every amending phrase quoted in VERSIONS must appear in it. Every
   substitution must match exactly as often as stated. A repealed subsection or paragraph keeps its number,
   followed by "[Repealed by ...]". Section headings are left as printed: no Act amends them.
3. Dates. Each version is dated by its in-force day: 12 July 1979 (Independence Day); 13 February 1995 (the
   commencement the 1995 Act states); 13 September 2013 and 28 September 2016 (publication of assent by exhibition
   at the Maneaba ni Maungatabu, the day an Act comes into operation under section 66(7) when it names no other);
   13 October 2018 (the commencement written on the 2018 Act).
4. Files, in the repository's names: preamble.md, chapter-NN.md (chapter and part titles), sec-NNN.md (one per
   section, "# N. Heading" then one line per subsection, paragraph or proviso), schedule-1.md, schedule-2.md and a
   short README.md naming the version, its sources and their sha256.
5. --commit makes one commit per version on HEAD, oldest first, replacing everything in constitution/. Author: the
   instrument, with an address that cannot exist, dated noon Pacific/Tarawa (+12:00) on its in-force day;
   committer: Lexifina, dated now (one second apart, never before HEAD's committer date). The first commit also
   adds this file. Files are written with plumbing (hash-object, a temporary index, commit-tree), so the working
   tree and its line-ending settings are not touched. --check rebuilds every version and compares the newest with
   constitution/ in HEAD, file by file.
"""
import argparse
import gzip
import hashlib
import html
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

COMMITTER = ('Lexifina', 'kiribati-law@lexifina.com')
TZ = '+1200'  # Pacific/Tarawa
XML_URL = 'https://www.legislation.gov.uk/uksi/1979/719/made/data.xml'
XML_SHA = '84076b0fb2ee460edeffd5bdcbf22d5f73f9b695381d4b0fd20b41d829407ac1'
PRINT_URL = 'https://www.legislation.gov.uk/uksi/1979/719/pdfs/uksi_19790719_en.pdf'
PRINT_SHA = '2158b52464c1e1f287e3ed4418569db60222b14b5b691a4d483c3f8b15181e90'  # read by eye, not by this script
WAYBACK = 'http://web.archive.org/web/{ts}id_/{url}'
COK257 = ('http://www.paclii.org/ki/legis/consol_act/cok257/', '20261013090401',
          '64ce7e276b9ed3abc2123b8a07ee5714c1b97c9818e94cf3571b5a5b5342c174')

# Slips in data.xml, checked against the printed Order: (file, wrong, right).
FIXES = [
    ('sec-008', 'except so far as that provisions or', 'except so far as that provision or'),
    ('sec-010', 'of the nature of the offence charge;', 'of the nature of the offence charged;'),
    ('sec-015', 'so far as that law makes provisions—', 'so far as that law makes provision—'),
    ('sec-069', 'the Maneaba in Maungatabu', 'the Maneaba ni Maungatabu'),
    ('sec-095', 'shall be sued in place of', 'shall be used in place of'),
    ('sec-107', 'The Maneaba in Maungatabu', 'The Maneaba ni Maungatabu'),
    ('sec-109', 'the Maneaba in Maungatabu', 'the Maneaba ni Maungatabu'),
    ('sec-115', 'Kauomanni-Beretitenti', 'Kauoman-ni-Beretitenti'),
    ('sec-128', 'the Maneaba in Maungatabu', 'the Maneaba ni Maungatabu'),
    ('sec-131', 'The provisions of subsection (1), (2), (3)', 'The provisions of subsections (1), (2), (3)'),
]

BLANK = 'I, .........................., swear by Almighty God [or solemnly affirm] that '
OATHS = {
    '1': BLANK + 'I will uphold the dignity of the office of Beretitenti, and will justly and faithfully carry out my '
         'duties in the administration of the Independent and Sovereign Republic of Kiribati in accordance with the '
         'Constitution and the law.',
    '2': BLANK + 'I will well and truly serve the Independent and Sovereign Republic of Kiribati in accordance with '
         'the Constitution and the law, and I do further swear [or solemnly affirm] that I will not directly or '
         'indirectly reveal such matters as shall be debated in Cabinet and committed to my secrecy, but that I '
         'will in all things be a true and faithful [Kauoman-ni-Beretitenti] [Minister] [Attorney-General].',
    '3': BLANK + 'I will be faithful and bear true allegiance to the Independent and Sovereign Republic of Kiribati, '
         'and that I will justly and faithfully carry out my duties as a Member of the Maneaba ni Maungatabu of '
         'Kiribati.',
    '4': BLANK + 'I will well and truly serve the Independent and Sovereign Republic of Kiribati as a judicial '
         'officer, and I will in all things uphold the Constitution and the law, and I will do right to all manner '
         'of people after the laws and usages of Kiribati, without fear or favour, affection or illwill.',
}


def repealed(act):
    return f'[Repealed by the {act}.]'


A95, A13 = 'Constitution (Amendment) Act 1995', 'Constitution (Amendment) Act 2013'
A16, A18 = 'Constitution (Amendment) Act 2016', 'Constitution (Amendment) Act 2018'
S55 = ['Subject to the provisions of the next following section and of section 118 (1) of this Constitution a person '
       'shall be qualified to be elected as an elected member of the Maneaba ni Maungatabu if, and shall not be so '
       'qualified unless-',
       '(a) he or she is a citizen of Kiribati;',
       '(b) he or she has attained the age of 21 years; and',
       '(c) any other requirements prescribed by law.']

# ops: ('sub', file, old, new, count) replaces in the body (not the heading); ('line', file, prefix, new) replaces
# the one line starting with prefix; ('body', file, lines) replaces the whole body.
VERSIONS = [
    dict(key='1979', author=('SI 1979/719', 'si-1979-719@legislation.gov.uk.invalid'), in_force='1979-07-12',
         title='the Constitution of Kiribati as made (SI 1979/719)',
         basis='Independence Day, 12 July 1979 (section 1(2) of the Kiribati Independence Order 1979)',
         source=XML_URL, ops=[], quotes=[]),
    dict(key='1995', act=A95, no='Act No. 1 of 1995', in_force='1995-02-13',
         basis='"Commencement: 13/2/1995" (assented 13/2/95)',
         source='http://www.paclii.org/ki/legis/num_act/ca1995268/', ts='20241024223438',
         changes='section 40 (ten other Ministers in place of eight); "Auditor General" for "Director of Audit" in '
                 'sections 100(2), 101(1), 113(5), 114(1) to (5), 115(4)(a) and 136(1)',
         ops=[('sub', 'sec-040', 'not more than eight other Ministers', 'not more than ten other Ministers', 1),
              ('sub', 'sec-100', 'office of Director of Audit', 'office of Auditor General', 1),
              ('sub', 'sec-101', 'offices of Director of Audit and', 'offices of Auditor General and', 1),
              ('sub', 'sec-113', 'Director of Audit, Commissioner', 'Auditor General, Commissioner', 1),
              ('sub', 'sec-114', 'There shall be a Director of Audit', 'There shall be an Auditor General', 1),
              ('sub', 'sec-114', 'Director of Audit', 'Auditor General', 5),
              ('sub', 'sec-115', 'report of the Director of Audit', 'report of the Auditor General', 1),
              ('sub', 'sec-136', 'or the Director of Audit to retire', 'or the Auditor General to retire', 1)],
         quotes=['Section 40 of the Constitution is amended by repealing the word "eight" in the second line and '
                 'substituting the word "ten"',
                 'Sections 100(2), 101(1), 113(5), 114(1), (2), (3), (4), and (5), 115(4)(a) and 136(1) of the '
                 'Constitution are amended by repealing the words "Director of Audit" wherever they occur therein '
                 'and substituting the words "Auditor General"',
                 'Section 114(1) of the Constitution is amended by repealing the word "a" occurring immediately '
                 'before the word "Director of Audit" in the first line and substituting the word "an"']),
    dict(key='2013', act=A13, no='Act No. 8 of 2013', in_force='2013-09-13',
         basis='assented 13 September 2013 and published by exhibition at the Maneaba ni Maungatabu the same day; '
               'the commencement line gives only "2013", so section 66(7) of the Constitution applies',
         source='http://www.paclii.org/ki/legis/num_act/ca2013268/', ts='20250130161350',
         changes='section 40 (eleven other Ministers in place of ten); section 76(2) repealed',
         ops=[('sub', 'sec-040', 'not more than ten other Ministers', 'not more than eleven other Ministers', 1),
              ('line', 'sec-076', '(2) No civil or criminal proceedings', '(2) ' + repealed(A13))],
         quotes=['is further amended by repealing the word "ten" and substituting the word "eleven"',
                 'Section 76 of the Constitution is amended by repealing subsection (2)',
                 'Published by exhibition at the Maneaba ni Maungatabu this 13 day of September 2013']),
    dict(key='2016', act=A16, no='Act No. 4 of 2016', in_force='2016-09-28',
         basis='assented 28 September 2016 and published by exhibition at the Maneaba ni Maungatabu the same day '
               '(both dates are written by hand on the Act); it names no commencement, so section 66(7) of the '
               'Constitution applies',
         source='http://www.paclii.org/ki/legis/num_act/ca2016268/', ts='20250130162025',
         changes='the Attorney General leaves the Cabinet and the Maneaba ni Maungatabu: section 40 (twelve other '
                 'Ministers, without the Attorney-General), 53(1)(c) repealed, 59(7), 113(5), 115(2) and (3)(c), '
                 'and the second oath in Schedule 1',
         ops=[('sub', 'sec-040', 'not more than eleven other Ministers, and the Attorney-General.',
               'not more than twelve other Ministers.', 1),
              ('line', 'sec-053', '(c) if he is not an elected member, the Attorney-General', '(c) ' + repealed(A16)),
              ('sub', 'sec-059', 'or any other Minister, or Attorney-General.', 'or any other Minister.', 1),
              ('sub', 'sec-113', 'Attorney-General (if he is not an elected member of the Maneaba), ',
               'Attorney-General, ', 1),
              ('sub', 'sec-115', 'or other Minister, or Attorney-General.', 'or other Minister.', 1),
              ('sub', 'sec-115', 'or other Minister, or Attorney-General, or to act as such',
               'or other Minister, or to act as such', 1),
              ('sub', 'schedule-1', 'and other Ministers, and Attorney-General.', 'and other Ministers.', 1),
              ('sub', 'schedule-1', '[Minister] [Attorney-General].', '[Minister].', 1)],
         quotes=['is further amended by repealing the word "eleven" and substituting the word "twelve"',
                 'repealing the words "and the Attorney General" after the word "Ministers"',
                 'substituting the comma with a fullstop after the word "Ministers"',
                 'Section 53(1)(c) of the Constitution is amended by repealing it',
                 'Section 59(7) of the Constitution is amended by repealing the words "or Attorney General" at the '
                 'end of the sentence and substituting the comma with a fullstop',
                 'Section 113(5) of the Constitution is amended by repealing the words in the bracket "(if he is not '
                 'a elected member of the Maneaba)"',
                 'Section 115(2) of the Constitution is amended by repealing the words "or Attorney General" and '
                 'substituting the comma with a fullstop after the word "Minister"',
                 'Section 115(3)(c) of the Constitution is amended by also repealing the words "or Attorney General" '
                 'after the word "Minister" and before the word "or"',
                 'Schedule 1(2) of the Constitution is amended by repealing the words "and Attorney General" and also '
                 'repealing the words in the square bracket "[Attorney General]" at the end of the Oath']),
    dict(key='2018', act=A18, no='Act No. 9 of 2018', in_force='2018-10-13',
         basis='"Commencement: 13/10/2018", written by hand on the Act (passed 27 August 2018)',
         source='http://www.paclii.org/ki/legis/num_act/ca2018268/', ts='20250130160542',
         changes='section 55 replaced (qualifications for elected membership: age 21 and any other requirements '
                 'prescribed by law)',
         ops=[('body', 'sec-055', S55)],
         quotes=['Section 55 is hereby amended by repealing the whole section and substituting with the following',
                 'Qualifications for elected membership'] + S55),
]


def git(repo, *args, env=None, inp=None):
    r = subprocess.run(['git', *args], cwd=repo, capture_output=True, input=inp, env=env)
    if r.returncode:
        sys.exit(f'git {" ".join(args)}: {r.stderr.decode("utf-8", "replace")}')
    return r.stdout.decode('utf-8')


def fetch(src, name, url):
    path = Path(src) / name
    if not path.exists():
        req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0 (law-text rebuild)'})
        for attempt in range(4):
            try:
                with urllib.request.urlopen(req, timeout=120) as r:
                    data = r.read()
                break
            except OSError as e:
                if attempt == 3:
                    sys.exit(f'{url}: {e}')
                time.sleep(10 * (attempt + 1))
        if data[:2] == b'\x1f\x8b':
            data = gzip.decompress(data)
        Path(src).mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    data = path.read_bytes()
    return data, hashlib.sha256(data).hexdigest()


def norm(s):
    return re.sub(r'\s+', ' ', s).strip()


def key(s):
    """Letters and digits only, lower case: for checking words against a source printed with other punctuation."""
    s = s.replace('’', "'").replace('“', '"').replace('”', '"')
    return re.sub(r'[^a-z0-9]', '', s.lower())


def ln(e):
    return e.tag.split('}')[1]


def lines(e):
    """One line per text block, numbered blocks prefixed "(n) "."""
    out = []
    for c in e:
        t = ln(c)
        if t == 'Text':
            out.append(norm(''.join(c.itertext())))
        elif t in ('P1', 'P2', 'P3', 'P4', 'P5'):
            num = c.find('./{*}Pnumber')
            sub = []
            for b in c:
                if ln(b) != 'Pnumber':
                    sub += lines(b)
            if sub and num is not None:
                sub[0] = f'({num.text.strip()}) ' + sub[0]
            out += sub
        elif t == 'OrderedList':
            for i, item in enumerate(c.findall('./{*}ListItem')):
                sub = lines(item)
                sub[0] = f'({"abcdefghijklmnopqrstuvwxyz"[i]}) ' + sub[0]
                out += sub
        elif t in ('P1para', 'P2para', 'P3para', 'P4para', 'P5para', 'Para', 'ListItem', 'UnorderedList', 'P',
                   'Proviso'):
            out += lines(c)
        elif t in ('Pnumber', 'Title', 'Number', 'TitleBlock', 'Reference', 'FootnoteRef'):
            pass
        else:
            raise SystemExit(f'unexpected element {t}')
    return out


SMALL = {'and', 'of', 'the', 'in', 'for', 'to', 'ni', 'on'}
ROMAN = ['I', 'II', 'III', 'IV', 'V', 'VI', 'VII', 'VIII', 'IX', 'X']


def title_case(s):
    words = norm(s).lower().split(' ')
    return ' '.join(w if i and w in SMALL else w[:1].upper() + w[1:] for i, w in enumerate(words))


def base(src):
    """The Constitution as made: {name: text}."""
    data, sha = fetch(src, 'si-1979-719-made.xml', XML_URL)
    if sha != XML_SHA:
        print(f'note: data.xml sha256 is {sha}, not {XML_SHA}; the checks below still apply', file=sys.stderr)
    root = ET.fromstring(data)
    part = next(e for e in root.iter() if ln(e) == 'Part' and
                norm(''.join(e.find('./{*}Title').itertext())) == 'THE CONSTITUTION OF KIRIBATI')
    files = {}
    pre = [norm(''.join(e.itertext())) for e in part.findall('./{*}P')]
    for p1 in part.findall('./{*}P1'):
        pre.append(p1.find('./{*}Pnumber').text.strip() + '. ' + ' '.join(x for pp in p1.findall('./{*}P1para') for x in lines(pp)))
    files['preamble'] = ['# Preamble'] + pre
    for ci, ch in enumerate(part.findall('./{*}Chapter')):
        body = [title_case(''.join(ch.find('./{*}Title').itertext()))]
        for pb in ch.findall('./{*}Pblock'):
            body.append(norm(''.join(pb.find('./{*}Number').itertext())) + ' – ' +
                        norm(''.join(pb.find('./{*}Title').itertext())))
        files[f'chapter-{ci + 1:02d}'] = [f'# Chapter {ROMAN[ci]}'] + body
        for g in ch.iter():
            if ln(g) != 'P1group':
                continue
            p1 = g.find('./{*}P1')
            n = int(p1.find('./{*}Pnumber').text.strip())
            title = norm(''.join(g.find('./{*}Title').itertext()))
            files[f'sec-{n:03d}'] = [f'# {n}. {title}'] + [x for pp in p1.findall('./{*}P1para') for x in lines(pp)]
    order_schedule = next(e for e in root.iter() if ln(e) == 'Schedule')  # the Order's one schedule
    scheds = [e for e in order_schedule.iter() if ln(e) == 'Schedule' and e is not order_schedule]
    assert len(scheds) == 2, 'expected Schedules 1 and 2'
    for s in scheds:
        num = norm(''.join(s.find('./{*}Number').itertext())).split()[-1]
        title = title_case(''.join(s.find('./{*}TitleBlock/{*}Title').itertext()))
        ref = norm(''.join(s.find('./{*}Reference').itertext()))
        body = [f'# Schedule {num}. {title}', ref]
        sb = s.find('./{*}ScheduleBody')
        if num == '1':
            for form in sb.findall('./{*}Form'):
                fn = form.find('./{*}Number').text.strip()
                body.append(f'{fn}. ' + norm(''.join(form.find('./{*}TitleBlock/{*}Title').itertext())) + '.')
                body.append(OATHS[fn])
        else:
            body += lines(sb)
        files[f'schedule-{num}'] = body
    secs = [k for k in files if k.startswith('sec-')]
    assert len(secs) == 139 and secs == [f'sec-{i:03d}' for i in range(1, 140)], 'expected sections 1 to 139'
    for f, wrong, right in FIXES:
        apply(files, ('sub', f, wrong, right, 1))
    return files


def apply(files, op):
    kind, f = op[0], op[1]
    head, body = files[f][0], files[f][1:]
    if kind == 'sub':
        old, new, count = op[2:]
        got = sum(l.count(old) for l in body)
        assert got == count, f'{f}: "{old}" found {got} times, expected {count}'
        body = [l.replace(old, new) for l in body]
    elif kind == 'line':
        prefix, new = op[2:]
        hits = [i for i, l in enumerate(body) if l.startswith(prefix)]
        assert len(hits) == 1, f'{f}: {len(hits)} lines start "{prefix}"'
        body[hits[0]] = new
    elif kind == 'body':
        body = list(op[2])
    files[f] = [head] + body


def check_oaths(src):
    data, sha = fetch(src, 'paclii-cok257.html', WAYBACK.format(ts=COK257[1], url=COK257[0]))
    text = html.unescape(re.sub(r'<[^>]+>', ' ', data.decode('utf-8', 'replace')))
    k = key(text)
    for n, oath in OATHS.items():
        assert key(oath) in k, f'oath {n} differs from PacLII'
    return sha


def check_act(src, v):
    data, sha = fetch(src, f'paclii-{v["source"].rstrip("/").rsplit("/", 1)[1]}.html',
                      WAYBACK.format(ts=v['ts'], url=v['source']))
    k = key(html.unescape(re.sub(r'<[^>]+>', ' ', data.decode('utf-8', 'replace'))))
    for q in v['quotes']:
        assert key(q) in k, f'{v["act"]}: not in the Act: {q}'
    return sha


def versions(src):
    files = base(src)
    shas = {'xml': hashlib.sha256((Path(src) / 'si-1979-719-made.xml').read_bytes()).hexdigest(),
            'cok257': check_oaths(src)}
    out = []
    for v in VERSIONS:
        if v.get('act'):
            shas[v['key']] = check_act(src, v)
            for op in v['ops']:
                apply(files, op)
        out.append((v, {k: list(t) for k, t in files.items()}))
    return out, shas


def readme(v, shas, retrieved):
    acts = [w for w in VERSIONS if w.get('act') and w['in_force'] <= v['in_force']]
    s = ['# Constitution of Kiribati', '',
         f'The Constitution of Kiribati (the Schedule to the Kiribati Independence Order 1979, SI 1979/719), '
         + (f'as amended to the {v["act"]} ({v["no"]}), in force from {v["in_force"]}.' if acts else
            f'as made, in force from {v["in_force"]}.'), '',
         f'- Base text: the official text of SI 1979/719 as made, from legislation.gov.uk, <{XML_URL}> '
         f'(sha256 `{shas["xml"]}`), retrieved {retrieved}. Ten conversion slips are corrected against the printed '
         f'Order, <{PRINT_URL}> (sha256 `{PRINT_SHA}`); Schedule 1 (an image in the XML) is transcribed from its page 1742 and matches '
         f'PacLII\'s consolidated text (Laws of Kiribati Revised Edition 1980), <{COK257[0]}> '
         f'(sha256 `{shas["cok257"]}`).']
    for w in acts:
        s.append(f'- {w["act"]} ({w["no"]}), in force {w["in_force"]}: {w["changes"]}. Text from PacLII, '
                 f'<{w["source"]}> (archived copy {w["ts"]}, sha256 `{shas[w["key"]]}`).')
    s += ['', 'Files: `preamble.md`, `chapter-NN.md` (chapter and part titles), `sec-NNN.md` (sections 1 to 139), '
          '`schedule-1.md` and `schedule-2.md`. A repealed subsection or paragraph keeps its number, followed by '
          '"[Repealed by ...]". Rebuilt by `tools/constitution/append.py`.', '']
    return '\n'.join(s)


def tree(files, v, shas, retrieved):
    out = {f'constitution/{k}.md': '\n'.join(t) + '\n' for k, t in files.items()}
    out['constitution/README.md'] = readme(v, shas, retrieved)
    return out


def message(v, prev, files, shas, had=()):
    changed = sorted(k for k in files if prev is None or files[k] != prev.get(k))
    if not v.get('act'):
        subj = f'Constitution of Kiribati as made (SI 1979/719), in force {v["in_force"]}: complete text'
        body = ('The Schedule to the Kiribati Independence Order 1979, from the official XML of the Order as made '
                '(legislation.gov.uk): the preamble, 10 chapter files, sections 1 to 139 and Schedules 1 and 2, one '
                f'file each. It replaces the incomplete text in constitution/, where {sum(1 for k in files if k.startswith("sec-") and f"constitution/{k}.md" not in had)} of the 139 sections had no file and '
                'several files held more than one section or the web page around the Order. Ten conversion slips '
                'in the XML are corrected against the printed Order ("provision", "charged", "ni Maungatabu", '
                '"used", "Kauoman-ni-Beretitenti", "subsections"). Schedule 1, the oaths, an image in the XML, is '
                'transcribed from the printed Order, page 1742, and matches PacLII\'s consolidated text word for '
                'word. Adds tools/constitution/append.py, which rebuilds this and the following versions.')
        trailers = [f'Source: {XML_URL}', f'Source-sha256: {shas["xml"]}']
    else:
        subj = f'Constitution of Kiribati as amended by the {v["act"]} ({v["no"]}), in force {v["in_force"]}'
        body = (f'The {v["act"]} ({v["no"]}): {v["changes"]}. Files changed: '
                + ', '.join(c + '.md' for c in changed if c != 'README') + '.')
        trailers = [f'Source: {v["source"]}', f'Source-archive: {WAYBACK.format(ts=v["ts"], url=v["source"])}',
                    f'Source-sha256: {shas[v["key"]]}', f'Amended-by: {v["act"]} ({v["no"]})']
    wrapped = []
    for para in body.split('\n'):
        line = ''
        for w in para.split(' '):
            if line and len(line) + 1 + len(w) > 110:
                wrapped.append(line)
                line = w
            else:
                line = f'{line} {w}' if line else w
        wrapped.append(line)
    return '\n'.join([subj, ''] + wrapped + ['', 'Law: Constitution of Kiribati', 'Kind: constitution',
                                               f'In-force: {v["in_force"]}', f'In-force-basis: {v["basis"]}']
                     + trailers) + '\n'


def commit_files(repo, parent, files, remove, author, adate, cdate, msg):
    idx = Path(tempfile.mkdtemp()) / 'index'
    env = dict(os.environ, GIT_INDEX_FILE=str(idx))
    git(repo, 'read-tree', parent, env=env)
    for path in remove:
        git(repo, 'update-index', '--force-remove', path, env=env)
    for path, data in files.items():
        oid = git(repo, 'hash-object', '-w', '--no-filters', '--stdin', inp=data.encode('utf-8')).strip()
        git(repo, 'update-index', '--add', '--cacheinfo', f'100644,{oid},{path}', env=env)
    tree = git(repo, 'write-tree', env=env).strip()
    env = dict(os.environ, GIT_AUTHOR_NAME=author[0], GIT_AUTHOR_EMAIL=author[1], GIT_AUTHOR_DATE=adate,
               GIT_COMMITTER_NAME=COMMITTER[0], GIT_COMMITTER_EMAIL=COMMITTER[1], GIT_COMMITTER_DATE=cdate)
    return git(repo, 'commit-tree', tree, '-p', parent, env=env, inp=msg.encode('utf-8')).strip()


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--src', required=True, help='folder for the downloaded sources')
    ap.add_argument('--retrieved', default=time.strftime('%Y-%m-%d'), help='retrieval date for README.md')
    ap.add_argument('--check', action='store_true')
    ap.add_argument('--commit', action='store_true')
    a = ap.parse_args()
    repo = Path.cwd()
    vs, shas = versions(a.src)
    newest = tree(vs[-1][1], vs[-1][0], shas, a.retrieved)
    if a.check:
        bad = 0
        have = [p for p in git(repo, 'ls-tree', '-r', '--name-only', 'HEAD', 'constitution/').splitlines()]
        for p in sorted(set(have) | set(newest)):
            got = git(repo, 'cat-file', 'blob', f'HEAD:{p}') if p in have else None
            if p.endswith('README.md'):
                continue
            if got != newest.get(p):
                bad += 1
                print('differs:', p)
        n = len([p for p in newest if not p.endswith('README.md')])
        print(f'{n - bad}/{n} files match')
        sys.exit(1 if bad else 0)
    if not a.commit:
        for p in git(repo, 'ls-files', 'constitution/').splitlines():
            if p not in newest and Path(p).exists():
                Path(p).unlink()
        for p, t in newest.items():
            Path(p).write_bytes(t.encode('utf-8'))
        print(f'wrote {len(newest)} files')
        return
    head = git(repo, 'rev-parse', 'HEAD').strip()
    t0 = max(int(time.time()), int(git(repo, 'log', '-1', '--format=%ct', head)))
    me = Path(__file__).resolve().relative_to(repo).as_posix()
    prev = None
    for i, (v, files) in enumerate(vs):
        have = git(repo, 'ls-tree', '-r', '--name-only', head, 'constitution/').splitlines()
        out = tree(files, v, shas, a.retrieved)
        if i == 0:
            out[me] = Path(__file__).read_bytes().decode('utf-8').replace('\r\n', '\n')
        author = v.get('author') or (f'{v["act"]} ({v["no"]})',
                                     re.sub(r'[^a-z0-9]+', '-', f'{v["act"]} {v["no"]}'.lower()).strip('-')
                                     + '@lexifina.invalid')
        head = commit_files(repo, head, out, [p for p in have if p not in out], author,
                            f'{v["in_force"]}T12:00:00{TZ}', f'{t0 + i} +0000', message(v, prev, files, shas, have))
        prev = files
        print(v['key'], head)
    print('HEAD is unchanged; push or reset to', head)


if __name__ == '__main__':
    main()
