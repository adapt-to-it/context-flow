import glob, json, os, time, hashlib, collections
cut = time.time() - 7 * 86400
per_turn = []; by_tool = collections.Counter(); dup = collections.Counter(); big = collections.Counter(); total = 0; kinds = collections.Counter()
for f in glob.glob(os.path.expanduser('~/.claude/projects/*/*.jsonl')):
    if os.path.getmtime(f) < cut: continue
    desktop = False; names = {}; seen_hash = set(); nreq = 0; counts = []; ids = set(); rows = []
    for line in open(f, errors='replace'):
        try: r = json.loads(line)
        except Exception: continue
        if r.get('entrypoint') == 'claude-desktop': desktop = True
        if r.get('isSidechain'): continue
        rows.append(r)
    if not desktop: continue
    for r in rows:
        if r.get('subtype') == 'compact_boundary': seen_hash = set(); continue
        t = r.get('type'); m = r.get('message') or {}; c = m.get('content')
        if t == 'user':
            is_result = isinstance(c, list) and any(b.get('type') == 'tool_result' for b in c)
            text = c if isinstance(c, str) else ' '.join(b.get('text', '') for b in c or [] if b.get('type') == 'text')
            if not is_result and not r.get('isMeta') and not text.lstrip().startswith(('<command-name>', '<local-command', '[context-fold]', '[fast-jev-compaction]', '<system-reminder', '<task-notification')):
                counts.append(0); kinds['request'] += len(text)
            for b in c if isinstance(c, list) else []:
                if b.get('type') != 'tool_result': continue
                x = b.get('content'); s = x if isinstance(x, str) else ''.join(y.get('text', '') for y in x or [] if isinstance(y, dict))
                name = names.get(b.get('tool_use_id'), '?'); name = 'mcp__*' if name.startswith('mcp__') else name
                by_tool[name] += len(s); total += len(s); kinds['tool result'] += len(s)
                if len(s) > 20000: big[name] += len(s)
                h = hashlib.md5(s.encode()).hexdigest()
                if len(s) > 500 and h in seen_hash: dup[name] += len(s)
                seen_hash.add(h)
        elif t == 'assistant':
            if m.get('id') not in ids and m.get('usage'):
                ids.add(m['id'])
                if counts: counts[-1] += 1
            for b in c if isinstance(c, list) else []:
                if b.get('type') == 'tool_use': names[b.get('id')] = b.get('name', '?'); kinds['tool input'] += len(json.dumps(b.get('input', {})))
                elif b.get('type') == 'text': kinds['assistant text'] += len(b.get('text', ''))
    per_turn += counts
n = sum(per_turn); per_turn.sort()
print('requests', n, 'turns', len(per_turn))
for lim in (10, 25, 50, 100): print('  requests inside turns longer than %d requests: %.0f%%' % (lim, 100 * sum(c for c in per_turn if c > lim) / n))
k = sum(kinds.values()); print('what the conversation is made of (characters):', {a: '%.0f%%' % (100 * b / k) for a, b in kinds.most_common()})
print('tool results by tool: share of result characters | exact repeat of an earlier result | in results over 20k chars')
for name, c in by_tool.most_common(8): print('  %-10s %5.1f%% | %5.1f%% | %5.1f%%' % (name, 100 * c / total, 100 * dup[name] / total, 100 * big[name] / total))
print('  all        100.0%% | %5.1f%% | %5.1f%%' % (100 * sum(dup.values()) / total, 100 * sum(big.values()) / total))
