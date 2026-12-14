# Post-mortem: checkout queue outage

The checkout queue stopped accepting writes at 09:12 UTC on 4 October 2026.

The on-call engineer acknowledged the page at 09:14 UTC.

A rollback of release 2026.10.3 restored writes at 09:49 UTC.

41 orders were affected and 41 refunds were issued, totalling 1,230.00 EUR.
