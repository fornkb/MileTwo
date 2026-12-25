"""Guarded, durable writes to the TMS.

enqueue.py  a confirmed proposal becomes one stored write, or a refusal
dispatch.py sends it, checks what really happened, retries with the same key
settle.py   the only place that ends a write and tells the customer
effects.py  compares the shipment before and after
"""
