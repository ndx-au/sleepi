# Disposable Immich resource measurements on Frodo

Signed Sleepi revision `8709eafc4609e65725df9566904993c7076360fa` supervised disposable Immich v3.4.2. The CSV contains the 244 original sample observations with identifying process and container fields omitted. A1 and A2 are awake windows. B1 and B2 are asleep windows. The collection order was A1, B1, B2, A2. Each window followed 60 seconds of settling and covered 300 seconds at five-second cadence on the same boot, with one daemon, a one-Hz independent peer and a 60-second idle poll.

| Collection order | Median available memory, MiB | Host idle CPU | Host iowait |
| --- | ---: | ---: | ---: |
| A1 awake | 10,240.72 | 95.011% | 0.187% |
| B1 asleep | 10,963.67 | 95.691% | 0.166% |
| B2 asleep | 10,927.47 | 95.714% | 0.161% |
| A2 awake | 10,191.11 | 95.147% | 0.173% |

Host available memory increased by 722.95 and 736.36 MiB during sleep. Aggregate idle CPU increased by 0.680 and 0.567 percentage points. Compute CPU fractions from endpoint tick deltas over all tick categories. Sleepi median RSS was about 42.6 MiB and median PSS about 39.0 MiB throughout. Its own CPU was 0.133–0.137% of one core. Reaped children added 0.257–0.260% awake and 0.077% asleep. The host counters include shared kernel and container-runtime work and other host load. The daemon counters omit live children. Empty cgroup values indicate a stopped fixture container.

A trusted Chromium click returned a valid Immich API response through Sleepi in 17.079 seconds at one-second sampling resolution. Worker readiness was confirmed at 17.169 seconds and the page restored at 17.727 seconds. No power meter was available.

The pair comparison measures the disposable workload. An operator decision requires separate field deployment, reboot and real-phone evidence. [Qualification issue](https://github.com/ndx-au/sleepi/issues/25)
