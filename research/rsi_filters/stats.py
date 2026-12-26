import json, pandas as pd
t = json.load(open('2026-11.json', encoding='utf-8')) + json.load(open('2026-12.json', encoding='utf-8'))
d = pd.DataFrame([x for x in t if x.get('system') == 'RSI Daily'])
print("passed values:", d['passed'].value_counts(dropna=False).to_dict(), "| exit missing:", d['exit'].isna().sum())
d = d[d['net'].notna()].copy()
d['entry_d'] = pd.to_datetime(d['entry_time'], unit='ms', utc=True).dt.tz_convert('Asia/Kolkata')
d['exit_d'] = pd.to_datetime(d['exit_time'], unit='ms', utc=True).dt.tz_convert('Asia/Kolkata')
d['days'] = (d['exit_d'] - d['entry_d']).dt.total_seconds() / 86400
d['pct'] = d['net'] / (d['entry'] * d['qty']) * 100
d['win'] = d['net'] > 0
print(f"\nRSI Daily closed trades: {len(d)}, {d.entry_d.min():%d %b} – {d.exit_d.max():%d %b}")
def summ(g):
    w, l = g[g.net > 0].net, g[g.net <= 0].net
    return pd.Series({'trades': len(g), 'won': len(w), 'win %': round(len(w) / len(g) * 100), 'net ₹': round(g.net.sum()),
                      'avg win ₹': round(w.mean()) if len(w) else 0, 'avg loss ₹': round(l.mean()) if len(l) else 0,
                      'profit factor': round(w.sum() / -l.sum(), 2) if l.sum() else None,
                      'avg % / trade': round(g.pct.mean(), 2), 'median days': round(g.days.median(), 1)})
print(summ(d).to_string())
for col in ['side', 'style']:
    print(f"\nBy {col}:"); print(d.groupby(col).apply(summ).to_string())
print("\nBy side & style:"); print(d.groupby(['side', 'style']).apply(summ).to_string())
d['month'] = d.entry_d.dt.strftime('%Y-%m')
print("\nBy entry month & side:"); print(d.groupby(['month', 'side']).apply(summ).to_string())
# per signal: one signal = symbol + side + first_seen time
d['sig'] = d.symbol + '|' + d.side + '|' + d.first_seen.map(lambda f: str((f or {}).get('time')))
s = d.groupby('sig').agg(symbol=('symbol', 'first'), side=('side', 'first'), entry=('entry_d', 'min'), net=('net', 'sum'),
                          rows=('net', 'size'), pct=('pct', 'mean'))
print(f"\nSignals: {len(s)}, won {(s.net > 0).sum()} ({(s.net > 0).mean():.0%}), net ₹{s.net.sum():,.0f}")
print("Signals by side:"); print(s.groupby('side').agg(n=('net', 'size'), won=('net', lambda x: (x > 0).sum()), net=('net', 'sum'), avgpct=('pct', 'mean')).round(2).to_string())
s = s.sort_values('net')
print("\nTop 8 signals:"); print(s.tail(8)[::-1][['symbol', 'side', 'entry', 'rows', 'net', 'pct']].round(2).to_string())
print("\nWorst 5 signals:"); print(s.head(5)[['symbol', 'side', 'entry', 'rows', 'net', 'pct']].round(2).to_string())
top = s.net.sort_values(ascending=False)
print(f"\nNet without the top 4 signals: ₹{top.iloc[4:].sum():,.0f}; without top 10: ₹{top.iloc[10:].sum():,.0f}")
print("\nExit reasons:"); print(d.groupby('reason').apply(summ)[['trades', 'win %', 'net ₹']].sort_values('trades', ascending=False).to_string())
print("\nNIFTY change field vs side (if any):", d.groupby('side').nifty.mean().round(2).to_dict())
