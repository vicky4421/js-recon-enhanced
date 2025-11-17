#!/usr/bin/env python3
"""
recon_js_gf_replace_autofix.py

GF -> Python-regex replacement recon script with Auto-Fix (B1 behavior):
- Attempts to repair broken PCRE patterns into valid Python regex.
- If repair fails, falls back to safe substring token search extracted from pattern.
- Writes only non-empty outputs to js_recon_output/<base>/regex_results/<pattern>.txt
- No npm, no external beautifier; uses safe splitting only (recommended).
"""

import argparse
import re
import sys
import os
from pathlib import Path
from urllib.parse import urlparse

import warnings
warnings.filterwarnings("ignore", category=DeprecationWarning)

# -------------------------
# Helpers (printing)
# -------------------------
def echo(msg, color=None):
    if color == "green":
        print("\033[92m" + msg + "\033[0m")
    elif color == "yellow":
        print("\033[93m" + msg + "\033[0m")
    elif color == "red":
        print("\033[91m" + msg + "\033[0m")
    else:
        print(msg)

def extract_filename_from_url(url):
    try:
        name = os.path.basename(urlparse(url).path)
        if name and "." in name:
            return name
    except Exception:
        pass
    return None

# -------------------------
# Arg parsing
# -------------------------
parser = argparse.ArgumentParser(description="JS recon using GF dump -> Python regex engine (auto-fix + substring fallback)")
parser.add_argument("input", nargs="?", help="local file path, or (if piped) optional URL to name output")
parser.add_argument("--dump", "-d", default="gf_patterns_dump.txt", help="path to gf_patterns_dump.txt (default ./gf_patterns_dump.txt or ~/.gf/gf_patterns_dump.txt)")
parser.add_argument("--out", "-o", default="js_recon_output", help="root output directory")
parser.add_argument("--no-split", action="store_true", help="disable safe splitting (scan raw JS as-is)")
parser.add_argument("--silent", action="store_true", help="suppress compile-warning details")
args = parser.parse_args()

# -------------------------
# Locate dump file (priority)
# -------------------------
user_dump = Path(args.dump)
local_dump = Path("gf_patterns_dump.txt")
home_dump = Path.home() / ".gf" / "gf_patterns_dump.txt"

if user_dump.exists():
    dump_path = user_dump
elif local_dump.exists():
    dump_path = local_dump
elif home_dump.exists():
    dump_path = home_dump
else:
    echo("[-] Could not find gf_patterns_dump.txt in any checked location:", "red")
    echo(f"    1) {user_dump}", "yellow")
    echo(f"    2) {local_dump}", "yellow")
    echo(f"    3) {home_dump}", "yellow")
    echo("\nGenerate the dump (example):", "yellow")
    echo('''  cd ~/.gf
  for f in *.json; do
    echo "###FILE: $f" >> ~/gf_patterns_dump.txt
    cat "$f" >> ~/gf_patterns_dump.txt
    echo "" >> ~/gf_patterns_dump.txt
  done
''')
    sys.exit(1)

echo(f"[*] Using gf dump: {dump_path}", "blue")

# -------------------------
# Detect piped vs file input
# -------------------------
piped = not sys.stdin.isatty()
input_arg = args.input if args.input else None
root_out = Path(args.out)
root_out.mkdir(parents=True, exist_ok=True)

if piped:
    if input_arg:
        extracted = extract_filename_from_url(input_arg)
        if extracted:
            base = Path(extracted).stem
            save_name = extracted
        else:
            base = "stdin_input"
            save_name = "piped_input.js"
    else:
        base = "stdin_input"
        save_name = "piped_input.js"
else:
    if not input_arg:
        echo("Usage:\n  python3 recon_js_gf_replace_autofix.py file.js\n  curl -s URL | python3 recon_js_gf_replace_autofix.py URL", "red")
        sys.exit(1)
    if not Path(input_arg).is_file():
        echo(f"[-] Local file not found: {input_arg}", "red")
        sys.exit(1)
    base = Path(input_arg).stem
    save_name = Path(input_arg).name

out_dir = root_out / base
out_dir.mkdir(parents=True, exist_ok=True)
echo(f"[*] Output directory: {out_dir}", "blue")

# -------------------------
# Read input (piped or local)
# -------------------------
if piped:
    js_raw = sys.stdin.read()
    src_path = out_dir / save_name
    src_path.write_text(js_raw, encoding="utf-8", errors="ignore")
    js_input_path = str(src_path)
else:
    js_input_path = input_arg

# -------------------------
# Safe splitting (recommended)
# -------------------------
echo("[*] Preparing JS for regex scanning (safe splitting)...", "blue")
raw_text = Path(js_input_path).read_text(encoding="utf-8", errors="ignore")

if args.no_split:
    data = raw_text
else:
    # Lightweight splitting (insert newlines at safe boundaries)
    data = raw_text
    data = data.replace(";", ";\n")
    data = data.replace("{", "{\n")
    data = data.replace("}", "}\n")
    data = data.replace("),", "),\n")
    data = data.replace("],", "],\n")
    # insert before keywords to create context boundaries
    for tok in ["return ", "const ", "let ", "var ", "function ", "class ", "import ", "export "]:
        data = data.replace(tok, "\n" + tok.strip() + " ")
    # collapse multiple blank lines
    data = re.sub(r'\n{2,}', '\n', data)

# Save a readable copy
readable_path = out_dir / "readable.js"
readable_path.write_text(data, encoding="utf-8", errors="ignore")

# -------------------------
# Parse the gf dump and extract patterns + flags (best-effort)
# -------------------------
dump_text = dump_path.read_text(encoding="utf-8", errors="ignore")

blocks = []
cur_name = None
cur_lines = []
for line in dump_text.splitlines():
    if line.strip().startswith("###FILE:"):
        if cur_name:
            blocks.append((cur_name, "\n".join(cur_lines)))
        cur_name = line.split("###FILE:",1)[1].strip()
        cur_lines = []
    else:
        if cur_name is not None:
            cur_lines.append(line)
if cur_name:
    blocks.append((cur_name, "\n".join(cur_lines)))

echo(f"[*] Parsed {len(blocks)} GF pattern blocks", "blue")

def extract_patterns_and_flags(block_text):
    """Extract "pattern" / "patterns" and "flags" string. Returns (patterns_list, flags)."""
    pats = []
    flags = ""
    m = re.search(r'"flags"\s*:\s*"([^"]+)"', block_text)
    if m:
        flags = m.group(1)
    for m in re.finditer(r'"pattern"\s*:\s*"((?:\\.|[^"\\])*)"', block_text):
        s = m.group(1)
        try:
            s = bytes(s, "utf-8").decode("unicode_escape")
        except Exception:
            pass
        pats.append(s)
    arr = re.search(r'"patterns"\s*:\s*\[([^\]]+)\]', block_text, re.DOTALL)
    if arr:
        inner = arr.group(1)
        for m in re.finditer(r'"((?:\\.|[^"\\])*)"', inner):
            s = m.group(1)
            try:
                s = bytes(s, "utf-8").decode("unicode_escape")
            except Exception:
                pass
            pats.append(s)
    # fallback single-quoted strings
    for m in re.finditer(r"'((?:\\.|[^'\\])*)'", block_text):
        s = m.group(1)
        try:
            s = bytes(s, "utf-8").decode("unicode_escape")
        except Exception:
            pass
        if s not in pats:
            pats.append(s)
    return pats, flags

# Build pattern_sources: name -> list of (pattern_str, flags_str)
pattern_sources = {}
for name, text in blocks:
    p_list, fstr = extract_patterns_and_flags(text)
    if p_list:
        pattern_sources[name] = [(p, fstr) for p in p_list]
    else:
        # salvage heuristic: collect any bare lines that look like regex-like content
        candidates = []
        for m in re.finditer(r'^\s*(/.+?/)\s*$', text, re.MULTILINE):
            cand = m.group(1).strip()
            candidates.append((cand.strip('/'), ""))
        if candidates:
            pattern_sources[name] = candidates

echo(f"[*] Extracted patterns for {len(pattern_sources)} GF entries", "blue")

# -------------------------
# Auto-fix helpers
# -------------------------
def gf_flags_to_re(flags_str):
    flags = 0
    if not flags_str:
        return flags
    for ch in flags_str:
        if ch.lower() == "i":
            flags |= re.IGNORECASE
        elif ch.lower() == "m":
            flags |= re.MULTILINE
        elif ch.lower() == "s":
            flags |= re.DOTALL
    return flags

def try_compile(pat, flags=0):
    try:
        return re.compile(pat, flags)
    except re.error:
        return None

def auto_fix_pattern(pat_orig):
    """
    Try multiple transformations to repair PCRE -> Python-compatible regex.
    Returns tuple (mode, compiled_re, debug_info):
      - mode == 'regex' : compiled_re is a re.Pattern
      - mode == 'substr' : compiled_re is a list of substring tokens to search
    debug_info contains info about applied fixes.
    """
    debug = []
    pat = pat_orig

    # 1) Strip leading/trailing slashes if used like /.../
    if pat.startswith("/") and pat.endswith("/") and len(pat) > 2:
        pat = pat[1:-1]
        debug.append("strip-delimiters")

    # 2) Unescape common \/ -> /
    if r"\/" in pat:
        pat = pat.replace(r"\/", "/")
        debug.append("unescape-slash")

    # 3) Remove PCRE inline modifiers such as (?-i) (?i:...) (?:...) comments like (?#...)
    #    We'll remove simple (?...) constructs that are not lookarounds.
    pat = re.sub(r'\(\?[<>!=:][^\)]*\)', '', pat)  # remove (?<...), (?:...), (?!...), (?=...), (?<=...), (?<!...)
    pat = re.sub(r'\(\?\#[^\)]*\)', '', pat)       # remove (?#comment)
    pat = re.sub(r'\(\?[imsx-]+\)', '', pat)       # remove (?i), (?s), (?m) tokens
    debug.append("strip-inline-mods")

    # 4) Fix unbalanced character classes: add closing ] if missing
    open_count = pat.count('[') - pat.count(']')
    if open_count > 0:
        pat = pat + (']' * open_count)
        debug.append(f"close-{open_count}-bracket")

    # 5) Escape stray unescaped ']' and '-' inside classes (basic)
    #    (we will just replace occurrences '\]' -> ']' already handled; avoid over-escaping)
    pat = pat.replace(r"\]", "]")

    # 6) Balance parentheses by adding missing ')' at end if more '(' than ')'
    paren_diff = pat.count('(') - pat.count(')')
    if paren_diff > 0:
        pat = pat + (')' * paren_diff)
        debug.append(f"close-{paren_diff}-paren")

    # 7) Remove some PCRE-only tokens that Python doesn't like (atomic groups, subroutine calls)
    pat = re.sub(r'\(\?>', '(', pat)   # atomic group -> normal group
    pat = re.sub(r'\\g<\w+>', '', pat) # subroutine calls unlikely in GF -> drop
    pat = re.sub(r'\(\?P<[^>]+>', '(', pat)  # named groups simplify

    # 8) Try compile directly
    cre = try_compile(pat, 0)
    if cre:
        debug.append("compiled-direct")
        return ('regex', cre, debug)

    # 9) Try with flags disabled/enabled (best-effort later will set flags)
    # (calling compile without passing flags; flags handled externally)
    # try some safe replacements: remove unescaped control sequences like \Q \E
    pat2 = pat.replace(r'\Q', '').replace(r'\E', '')
    cre = try_compile(pat2, 0)
    if cre:
        debug.append("compiled-after-QL-E-strip")
        return ('regex', cre, debug)

    # 10) If still fails -> build substring tokens: find all alnum/./_/ - sequences length>=4
    tokens = re.findall(r'[A-Za-z0-9/_\.\-]{4,}', pat_orig)
    tokens = [t for t in sorted(set(tokens), key=lambda x: -len(x))]  # longest-first
    if tokens:
        debug.append(f"substr-tokens-{len(tokens)}")
        return ('substr', tokens, debug)

    # 11) fallback: escape the cleaned pattern as literal and try compile
    esc = re.escape(pat)
    cre = try_compile(esc, 0)
    if cre:
        debug.append("compiled-as-escaped-literal")
        return ('regex', cre, debug)

    # 12) last resort: use original pattern tokens of length >=3
    tokens2 = re.findall(r'[A-Za-z0-9]{3,}', pat_orig)
    tokens2 = [t for t in sorted(set(tokens2), key=lambda x: -len(x))]
    if tokens2:
        debug.append("substr-fallback-tokens")
        return ('substr', tokens2, debug)

    # nothing found — return substring empty list to ensure no crash
    debug.append("no-fix-found")
    return ('substr', [], debug)

# -------------------------
# Compile all patterns (auto-fix included)
# -------------------------
compiled_dict = {}  # name -> list of tuples (mode, compiled_or_tokens, orig_pattern, flags_str, debug_list)
compile_warnings = []

for name, patlist in pattern_sources.items():
    compiled_dict[name] = []
    for pat_str, flags_str in patlist:
        # map GF flags to Python re flags (we'll pass these when using compiled regex)
        re_flags = 0
        if flags_str:
            for ch in flags_str:
                if ch.lower() == 'i':
                    re_flags |= re.IGNORECASE
                elif ch.lower() == 'm':
                    re_flags |= re.MULTILINE
                elif ch.lower() == 's':
                    re_flags |= re.DOTALL

        # try naive compile first
        cre = None
        try:
            cre = re.compile(pat_str, re_flags)
            compiled_dict[name].append(('regex', cre, pat_str, flags_str, ['compiled-direct']))
            continue
        except re.error:
            # attempt auto-fix
            mode, cre_or_tokens, debug = auto_fix_pattern(pat_str)
            if mode == 'regex' and cre_or_tokens:
                # if auto-fixed compiled object returned, we still might need the flags applied
                # re.compile returned pattern without flags; if flags required, re.compile can accept flags
                # But cre_or_tokens is compiled with default flags; re.compile accepts flags only at compile time.
                # We'll recompile with flags if debug indicates compiled-direct isn't present.
                try:
                    # try to compile the same pattern string with flags applied:
                    pat_to_compile = cre_or_tokens.pattern
                    cre_with_flags = re.compile(pat_to_compile, re_flags)
                    compiled_dict[name].append(('regex', cre_with_flags, pat_to_compile, flags_str, debug))
                except re.error:
                    # fallback: use the compiled cre without flags (still useful)
                    compiled_dict[name].append(('regex', cre_or_tokens, cre_or_tokens.pattern, flags_str, debug))
            elif mode == 'substr':
                tokens = cre_or_tokens
                compiled_dict[name].append(('substr', tokens, pat_str, flags_str, debug))
            else:
                compile_warnings.append((name, pat_str, flags_str, debug))

# Report a few compile warnings unless silent
if compile_warnings and not args.silent:
    echo("[!] Some patterns were not auto-fixed cleanly (sample):", "yellow")
    for i, (n,p,f,dbg) in enumerate(compile_warnings[:20]):
        echo(f"  - {n}: {p}   flags={f}   debug={dbg}", "yellow")
    if len(compile_warnings) > 20:
        echo(f"  ... and {len(compile_warnings)-20} more", "yellow")

# -------------------------
# Run compiled patterns and write outputs
# -------------------------
regex_out = out_dir / "regex_results"
found_any = False
echo("[*] Running compiled GF patterns (regex + substring fallback)...", "blue")

for name, compiled_list in compiled_dict.items():
    matches = []
    for mode, compiled_obj, orig_pat, flags_str, debug in compiled_list:
        if mode == 'regex' and compiled_obj:
            try:
                found = compiled_obj.findall(data)
            except Exception:
                # Skip runtime errors for safety
                found = []
            # normalize tuple groups
            for item in found:
                if isinstance(item, tuple):
                    sel = next((x for x in item if x), None)
                    if sel:
                        matches.append(str(sel))
                else:
                    matches.append(str(item))
        elif mode == 'substr':
            tokens = compiled_obj  # list of tokens to search
            for tok in tokens:
                # find all occurrences of token in data; we just report the token itself as match
                if tok and tok in data:
                    matches.append(tok)
        else:
            # unknown mode, skip
            pass

    # unique & cleaned
    cleaned = sorted({m.strip() for m in matches if m and str(m).strip()})
    if cleaned:
        found_any = True
        regex_out.mkdir(parents=True, exist_ok=True)
        out_file = regex_out / f"{name}.txt"
        with open(out_file, "w", encoding="utf-8", errors="ignore") as fh:
            fh.write("# source_gf_file: " + name + "\n")
            fh.write("# patterns and flags executed (pattern shown as original):\n")
            for mode, compiled_obj, orig_pat, flags_str, debug in compiled_list:
                fh.write(f"# mode={mode} flags={flags_str} debug={debug} original={orig_pat}\n")
            fh.write("\n")
            fh.write("\n".join(cleaned))
        echo(f"[+] {name} -> {len(cleaned)} matches", "green")

if not found_any:
    echo("[-] No matches found across GF patterns", "yellow")
else:
    echo(f"[✔] Regex results saved → {regex_out}", "green")

echo(f"\n[✔] Recon complete → {out_dir}", "green")
