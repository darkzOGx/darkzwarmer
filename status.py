import sqlite3, collections
c = sqlite3.connect('warmup.db')

# Per-domain: inbox count, day distribution, sends today, total sends, total replies received
rows = c.execute("""
  select i.domain,
         count(distinct i.email)                                as inboxes,
         min(w.current_day), max(w.current_day),
         sum(w.emails_sent_today)                                as sent_today
  from inboxes i join warmup_state w on w.inbox_email = i.email
  group by i.domain order by i.domain
""").fetchall()
print(f"{'domain':40s} {'inb':>4} {'day_min':>7} {'day_max':>7} {'sent_today':>10}")
for r in rows:
    print(f"{r[0]:40s} {r[1]:>4} {r[2]:>7} {r[3]:>7} {r[4]:>10}")

print()
print("-- sends per domain (lifetime) --")
sends = c.execute("""
  select substr(from_email, instr(from_email,'@')+1) as dom, count(*)
  from send_log group by dom order by 2 desc
""").fetchall()
for d, n in sends:
    print(f"  {d:40s} {n:>6}")

print()
print("-- replies received per recipient domain (lifetime) --")
reps = c.execute("""
  select substr(to_email, instr(to_email,'@')+1) as dom, count(*)
  from reply_log group by dom order by 2 desc
""").fetchall()
for d, n in reps:
    print(f"  {d:40s} {n:>6}")

print()
print("-- sends in last 7 days per domain --")
recent = c.execute("""
  select substr(from_email, instr(from_email,'@')+1) as dom, count(*)
  from send_log
  where sent_at >= datetime('now','-7 day')
  group by dom order by 2 desc
""").fetchall()
for d, n in recent:
    print(f"  {d:40s} {n:>6}")

print()
print("-- day distribution per domain --")
dd = c.execute("""
  select i.domain, w.current_day, count(*)
  from inboxes i join warmup_state w on w.inbox_email=i.email
  group by i.domain, w.current_day order by i.domain, w.current_day
""").fetchall()
cur = None
for dom, day, n in dd:
    if dom != cur:
        print(f"  {dom}:")
        cur = dom
    print(f"     Day {day}: {n} inbox(es)")
