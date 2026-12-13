import csv
import sys

latest = {}
for row in csv.DictReader(sys.stdin):
    job = row["job"]
    attempt = int(row["attempt"])
    if job not in latest or attempt > latest[job][0]:
        latest[job] = (attempt, set())
    if attempt == latest[job][0]:
        latest[job][1].add(row["status"])

for job, (attempt, statuses) in latest.items():
    if len(statuses) > 1:
        raise SystemExit(f"{job}, attempt {attempt}: conflicting statuses {sorted(statuses)}")

writer = csv.writer(sys.stdout, lineterminator="\n")
writer.writerow(["job", "attempt", "status"])
for job in sorted(latest):
    attempt, statuses = latest[job]
    writer.writerow([job, attempt, next(iter(statuses))])
