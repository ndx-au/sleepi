# Confirm idle before automatic stop

An idle probe can sample an empty queue just before a request creates a job.
Counting current connections alone misses the case where the request also
finishes before the answer arrives.

For automatic sleep, repeat the probe only after a candidate passes the
shared policy. Keep serving while confirming. Recheck the ready generation,
wake hold, in-flight count and request revision. With vetoes enabled even a
short request during confirmation invalidates an otherwise quiet result.
Publish one decision per interval, using the final sample. This adds up to
one probe timeout for a shutdown candidate. Check mode stays read-only.

The application owns the final barrier for out-of-band work. It must fence
new producers and check queue and worker state as part of graceful teardown.
Two reads cannot guarantee exclusion across a manager command. Leave
automatic sleep off if this contract cannot be met.
