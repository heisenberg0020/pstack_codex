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

writer = csv.writer(sys.stdout, lineterminator="\n")
writer.writerow(["job", "attempt", "status"])
for job in sorted(latest):
    attempt, statuses = latest[job]
    status = next(iter(statuses)) if len(statuses) == 1 else "needs_review"
    writer.writerow([job, attempt, status])
