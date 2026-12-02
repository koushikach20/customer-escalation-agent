---
doc_id: refund-timelines-and-methods
title: Refund Timelines and Methods
version: "1"
status: current
effective_date: 2026-01-01
---

# Refund Timelines and Methods

## 1. Methods

1.1 Refunds are issued to the original payment method.
1.2 UPI and wallet refunds complete within 24 hours. Card refunds take 5 to 7 business days.
1.3 For cash on delivery orders, collect bank details and refund by bank transfer.

## 2. Failures

2.1 When a refund attempt returns a failed status, retry once with the same idempotency key. If it fails again, escalate.
