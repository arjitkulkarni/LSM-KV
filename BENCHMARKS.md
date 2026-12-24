# Benchmarks

Every number on this page was printed by the project's own harness and pasted
here by `bench/report.py`; nothing is typed by hand. The raw output (JSON per
run, including the exact command line) is in [`results/`](results/). To
regenerate all of it from scratch:

```bash
bench/run_all.sh            # full methodology, ~90 min on a laptop
QUICK=1 bench/run_all.sh    # 10-minute smoke version
```

## How the numbers were measured

This is the part that has to survive questioning.

| Rule | Why |
|---|---|
| **Fresh load per repetition**, then `WaitForCompactions()` | Every rep starts from the same settled LSM shape instead of inheriting the previous rep's compaction debt. |
| **5 s warmup, then 20 s fixed-duration steady state** | Warmup fills the block cache and lets compaction reach equilibrium. Fixed *duration*, not fixed op count, so a slow configuration cannot finish early and look fast. |
| **Per-thread HDR-style histograms** (7 sub-bucket bits: ≤ 0.78% error, reported value is the bucket's upper edge) | p50/p99/p99.9 without storing samples, and without cross-thread contention in the load generator itself. |
| **Open-loop mode** (`--rate`) alongside closed loop | Avoids *coordinated omission*: latency is measured from when a request was *scheduled*, not when the generator got around to sending it. See [the open-loop section](#coordinated-omission-closed-vs-open-loop). |
| **5 repetitions, median of each metric** | One outlier rep (a background compaction landing in the window) cannot move the headline. On this laptop reps differ from each other far more than seconds within a rep do, so more short reps beat fewer long ones. |
| **Every comparison is interleaved** (`bench/ab.py`) | Before/after, 1 vs 8 shards and LSM-KV vs LevelDB run one rep at a time in alternating order (A B, B A, A B), so slow drift in the machine hits both sides equally. See [measurement lessons](#measurement-lessons). |
| **Environment logged with every result** | CPU model, core count, OS build, compiler, flags, UTC time and the literal command line are embedded in each JSON file. |
| **CPU governor / page cache** | On Linux, `run_all.sh` pins the governor to `performance` and drops the page cache when it has `sudo`. The results below come from a Windows laptop, where neither applies: the power plan was *Balanced*, and all runs are warm-cache (a fresh DB is written, then read back while its files are still cached). |
| **The machine is kept awake** | Benchmark processes call `SetThreadExecutionState` so a laptop cannot suspend mid-measurement. |

Workloads follow YCSB's core definitions: **A** 50/50 read/update, **B** 95/5
read/update, **C** read-only, **D** 95/5 read/insert with reads skewed to the
newest keys, **F** 50/50 read / read-modify-write. Keys are `"user" +
FNV-64(i)`; the Zipfian generator is YCSB's (θ = 0.99, scrambled so hot keys
are spread over the key space). Values are 100 bytes. Unless stated
otherwise: 1,000,000 records, 8 client threads, 4 MiB memtable, 8 memtable
shards, 10-bit Bloom filters, 8 MiB block cache, `sync=false` (acked once the
WAL record is in the OS page cache).

### Environment

<!-- BEGIN:env -->
| | |
|---|---|
| CPU | AMD Ryzen 9 8940HX with Radeon Graphics (32 hardware threads) |
| Memory | 23.1 GiB |
| OS | Windows 11 Home Single Language 26H2 (build 26300) |
| CPU governor | n/a (Windows power plan) |
| Compiler | gcc 14.2.0 |
| Build | `GNU 14.2.0 | Release |  -O3 -DNDEBUG` |
| Generated | 2026-12-24T10:48:29Z |
<!-- END:env -->

---

## YCSB at 8 threads

<!-- BEGIN:ycsb -->
| Workload | Keys | Throughput (ops/s, median) | Reps min–max | p50 | p99 | p99.9 | Per-op p99 |
|---|---|---:|---:|---:|---:|---:|---|
| load | sequential-hashed | 234,994 | 219k–246k | 22.5 µs | 70.7 µs | 369 µs | insert 70.7 µs |
| A | uniform | 291,759 | 291k–296k | 14.3 µs | 63.5 µs | 387 µs | read 68.6 µs, update 48.6 µs |
| A | zipfian | 491,925 | 425k–559k | 11.5 µs | 49.7 µs | 140 µs | read 38.4 µs, update 58.1 µs |
| B | uniform | 528,093 | 512k–662k | 11.6 µs | 51.7 µs | 101 µs | read 52.0 µs, update 26.2 µs |
| B | zipfian | 1,023,510 | 945k–1.0M | 3.5 µs | 42.2 µs | 75.3 µs | read 42.5 µs, update 28.7 µs |
| C | uniform | 595,347 | 561k–607k | 11.8 µs | 38.9 µs | 101 µs | read 38.9 µs |
| C | zipfian | 716,881 | 381k–878k | 10.6 µs | 39.9 µs | 81.4 µs | read 39.9 µs |
| D | latest | 1,010,390 | 998k–1.2M | 3.0 µs | 48.1 µs | 96.3 µs | read 48.6 µs, insert 33.5 µs |
| D | uniform | 401,599 | 383k–473k | 15.4 µs | 63.7 µs | 118 µs | read 64.5 µs, insert 31.1 µs |
| F | uniform | 232,396 | 216k–234k | 27.5 µs | 96.8 µs | 221 µs | read 84.0 µs, rmw 106 µs |
| F | zipfian | 474,995 | 276k–497k | 13.1 µs | 63.7 µs | 136 µs | read 46.3 µs, rmw 73.2 µs |
<!-- END:ycsb -->

The *Reps min–max* column is there on purpose. This is a laptop on a
Balanced power plan with turbo boost and thermal limits, so individual
repetitions of the same configuration vary noticeably. That is why the
headline is the median of five and not the best run.

Reads are served from the memtable, the block cache or one positional read
per SSTable touched; updates cost one WAL append (amortized over the commit
group) and one memtable insert. The update tail (p99.9) is where background
flushes and compactions show up.

**Why read-only C is slower than read-mostly B:** in A, B and F the
Zipfian-hot keys keep being rewritten, so their newest versions sit in the
memtable and a read never leaves memory. In C nothing is written after the
load, so every read goes to the SSTables: Bloom filter, index, then the 8 MiB
block cache, which holds only a slice of the ~124 MiB dataset, or a
positional read plus CRC check. This is the LSM trade-off in miniature:
recently written data is the cheapest to read. The uniform rows show the same
effect harder, because nothing is hot enough to stay cached.

## Component micro-benchmarks

<!-- BEGIN:micro -->
| Measurement | Value |
|---|---:|
| skiplist insert (1M random u64) | 278 ns |
| skiplist lookup | 387 ns |
| std::map insert (same keys) | 499 ns |
| std::map lookup | 462 ns |
| memtable insert, 1 shard | 1,426 ns |
| memtable insert, 8 shards | 1,543 ns |
| memtable get | 1,801 ns |
| memtable bytes per entry (16 B key, 100 B value) | 149 B |
| memtable overhead per entry | 32.59 B |
| CRC32C (software, slicing-by-8) | 2.87 GB/s |
| Bloom probe (10 bits/key) | 167 ns |
| WAL append, 128 B records, no fsync | 519,576 rec/s |
| fsync p50 (this disk) | 283 µs |
| fsync p99 (this disk) | 2,753 µs |
| memtable 8-thread inserts, 1 shard | 0.23 M/s |
| memtable 8-thread inserts, 8 shards | 0.97 M/s |
| LRU cache 8-thread lookups, 1 shard | 1.57 M/s |
| LRU cache 8-thread lookups, 16 shards | 9.81 M/s |
<!-- END:micro -->

## Bloom filter sweep

What each extra bit of filter per key buys. Filter-level false positives are
measured on 1,000,000 keys that were never inserted. The engine-level columns
come from a DB with a realistic multi-level shape and the **block cache
disabled**, so every data-block fetch is a real file read counted by
`lsmkv_sst_block_reads_total`.

<!-- BEGIN:bloom -->
| bits/key | k | FP rate (measured) | FP rate (theory) | block reads / negative Get | block reads / positive Get | negative Get |
|---:|---:|---:|---:|---:|---:|---:|
| 0 | — | — (no filter) | — | 1.432 | 1.355 | 7.3 µs |
| 4 | 2 | 15.47% | 15.48% | 0.242 | 1.076 | 1.7 µs |
| 6 | 4 | 5.65% | 5.61% | 0.084 | 1.024 | 1.1 µs |
| 8 | 5 | 2.19% | 2.17% | 0.031 | 1.008 | 0.8 µs |
| 10 | 6 | 0.84% | 0.84% | 0.013 | 1.003 | 0.6 µs |
| 14 | 9 | 0.13% | 0.12% | 0.002 | 1.000 | 0.6 µs |
<!-- END:bloom -->

Without a filter, a lookup for an absent key pays one block read for every
SSTable whose key range covers it (every L0 file plus one per deeper level).
With 10 bits/key that drops to roughly `tables × FP rate`. 10 bits/key is
the default because going from 10 to 14 bits costs 40% more filter memory to
save a fraction of a read per miss.

## Performance pass: finding and fixing the top bottleneck

### The symptom

A first scaling run showed write throughput **falling** as client threads
were added, while memtable sharding (1 vs 8 locks) changed almost nothing.
So the memtable mutex, the obvious suspect, was not the bottleneck.

### The diagnosis (from the engine's own metrics)

Two histograms were added to the write path: time a writer waits in the
commit queue, and time the group leader spends appending to the WAL. The
harness output that decided the fix is kept verbatim in
[`results/perf/00-diagnosis-before-fix.txt`](results/perf/00-diagnosis-before-fix.txt):

```
load, 8 threads:  147,725 ops/s | mean group 3.44 writers
                  queue wait p50 41.0 us | WAL append p50 3.5 us
```

The serialized work per commit group (the WAL append) took ~3.5 µs, but a
group cycle took 3.44 writers ÷ 147.7k ops/s ≈ **23 µs**. The other ~20 µs
was hand-off: every follower and the next leader slept on a condition
variable, paid an OS wake-up, then re-acquired the DB mutex one by one.

### The fix (exactly one change)

Queued writers now wait on an atomic per-writer state with a three-phase
strategy: spin ~200 `pause` instructions, then `yield` for up to 100 µs, then
block on the condition variable. Leadership and completion are published
with a release-store under the DB mutex, so a sleeping writer can never miss
its wake-up. `Options::adaptive_write_wait = false` restores the old
behaviour, which is how the "before" column is reproduced.

A use-after-free was caught while writing this: the leader originally read
`writer->blocked` *after* publishing `kDone`. A spinning follower can
observe `kDone`, return and destroy its stack-allocated `Writer` in that
window. The leader now reads `blocked` first; the reasoning is in
`DBImpl::SetWriterState`.

### Result: write-only load

<!-- BEGIN:scaling-load -->
| Threads | Baseline (block on condvar) | After fix (spin → yield → block) | Speed-up | Mean group size (after) | Queue wait p50 before → after |
|---:|---:|---:|---:|---:|---|
| 1 | 228,535 | 213,255 | 0.93× | 1.00 | 0.0 µs → 0.0 µs |
| 2 | 124,829 | 228,625 | 1.83× | 1.00 | 9.2 µs → 1.3 µs |
| 4 | 117,758 | 230,894 | 1.96× | 1.95 | 21.5 µs → 5.9 µs |
| 8 | 82,057 | 230,943 | 2.81× | 3.29 | 71.7 µs → 12.3 µs |
| 16 | 72,084 | 226,933 | 3.15× | 4.97 | 168 µs → 18.4 µs |
<!-- END:scaling-load -->

### Result: YCSB A (50% updates)

<!-- BEGIN:scaling-A -->
| Threads | Baseline (block on condvar) | After fix (spin → yield → block) | Speed-up | Mean group size (after) | Queue wait p50 before → after |
|---:|---:|---:|---:|---:|---|
| 1 | 320,789 | 307,450 | 0.96× | 1.00 | 0.0 µs → 0.0 µs |
| 2 | 265,970 | 382,060 | 1.44× | 1.01 | 0.1 µs → 0.7 µs |
| 4 | 261,122 | 419,025 | 1.60× | 1.48 | 16.1 µs → 3.1 µs |
| 8 | 154,691 | 579,844 | 3.75× | 2.38 | 71.7 µs → 5.1 µs |
| 16 | 174,385 | 458,062 | 2.63× | 3.86 | 127 µs → 14.3 µs |
<!-- END:scaling-A -->

### Memtable sharding, for the record

<!-- BEGIN:shards -->
| Memtable shards | Throughput (ops/s) | p99 |
|---:|---:|---:|
| 1 | 387,286 | 86.5 µs |
| 8 | 467,326 | 54.5 µs |
<!-- END:shards -->

Eight shards help a little here, but the reps of the two variants overlap, and
the effect is small next to the hand-off fix.

### What would be next

The fix leaves the commit pipeline serialized on one leader at a time.
Past 8 threads, WAL-append time itself grows (more bytes per group, plus
cache-line traffic on shared counters). The next steps would be pipelined
writes (next group's WAL append overlaps this group's memtable inserts) and
per-core metric counters. Per the one-change rule they are not done here.
On Linux, `bench/profile.sh` records `perf` + a FlameGraph for workload A at
8 threads, to confirm with a sampling profiler what these metrics suggest.

## Coordinated omission: closed vs open loop

A closed-loop generator sends the next request only after the previous one
returns. When the engine stalls for 50 ms, that thread sends nothing for
50 ms, so the requests a real client *would* have sent during the stall,
each of which would have waited, never get recorded. The histogram ends up
describing a server that never stalled. Open-loop mode fixes the send times
in advance (`--rate`) and measures each request from its scheduled start, so
queueing behind a stall is charged to the requests that queued.

The rows below come from workload A. The first row is a closed-loop
calibration run made immediately before the open-loop runs, and the offered
rates are percentages of it. "Service time" is measured from the actual
send, i.e. what a closed-loop harness would have reported for the same
requests. The 110% row is an overload on purpose: service time still looks
healthy there, while real latency is a queue that grows for the whole
window.

Read the tail as "milliseconds, not microseconds" rather than as a smooth
curve. At these rates p99 depends on whether one long pause (a flush, a
compaction, the OS) lands in the window and how long its backlog takes to
drain, so a lower rate can show a worse p99 than a higher one.

<!-- BEGIN:openloop -->
| Mode | Offered rate | Achieved (ops/s) | p50 | p99 | p99.9 | Service-time p99 |
|---|---:|---:|---:|---:|---:|---:|
| closed loop (calibration: max) | — | 403,774 | 12.2 µs | 69.1 µs | 283 µs | = latency |
| open loop @ 50% of max | 201,887 | 201,888 | 5.6 µs | 2.80 ms | 23.59 ms | 56.3 µs |
| open loop @ 80% of max | 323,019 | 323,023 | 5.8 µs | 120.06 ms | 200.28 ms | 47.6 µs |
| open loop @ 95% of max | 383,585 | 383,601 | 6.0 µs | 33.03 ms | 71.83 ms | 37.1 µs |
| open loop @ 110% of max **(overloaded)** | 444,151 | 430,220 | 60.9 µs | 624.95 ms | 1.2 s | 49.2 µs |
<!-- END:openloop -->

## Observability: reproducing a write-stall regression

The memtable was deliberately shrunk from 4 MiB to 64 KiB. Each flush then
produces a tiny L0 file, L0 hits the slowdown and stop triggers, and writers
stall while compaction catches up. The harness sampled the engine's metrics
once per second (`--timeseries`); the backlog and stall series are plotted on
the project site and can be watched live in the Grafana dashboard
(`observability/`).

<!-- BEGIN:stall -->
| Memtable | Throughput (ops/s) | update p99 | p99.9 (all) | Write stalls | Time stalled |
|---|---:|---:|---:|---:|---:|
| 4096 KiB | 492,935 | 62.2 µs | 194 µs | 589 | 9.40 s |
| 64 KiB (regression) | 28,142 | 15.86 ms | 24.64 ms | 7,050 | 93.66 s |
<!-- END:stall -->

## Crash matrix

`tools/crash_matrix.py` runs `lsmkv-stress` under continuous load, logs
every write the engine *acknowledged*, and kills the process at a random
moment: SIGKILL (TerminateProcess on Windows), SIGKILL plus a torn WAL tail
(partial record, garbage or zero-fill), or an injected fsync failure. After
each crash it reopens the DB and checks that every acknowledged write is
present with a value at least as new as the last ack, that every stored
value passes its embedded checksum, and that a full scan is sorted and
clean. The DB directory persists across iterations, so later crashes hit a
DB with many SSTables and compactions in flight.

<!-- BEGIN:crash -->
| | |
|---|---|
| Iterations | 200 (kill: 77, kill-sync: 36, torn-tail: 54, fsync-fail: 33) |
| Failures | **0** |
| Acknowledged writes verified after restart | 12,605,952 |
| Recovery (Open) time | p50 12.5 ms, max 49.3 ms |
| WAL replayed per restart | max 511,682 bytes |
| Wall clock | 736 s, seed 20260923 |
<!-- END:crash -->

The same matrix also runs every night in GitHub Actions on Linux (GCC 14).
GitHub deletes the raw artifacts after 90 days, so
[`tools/nightly_history.py`](tools/nightly_history.py) archives them and
recomputes these totals from the per-iteration records; the per-night rows are
in [`results/nightly_history.json`](results/nightly_history.json).

<!-- BEGIN:nightly -->
| | |
|---|---|
| CI runs | 62 (2026-10-02 to 2026-12-24), a new random seed each run |
| Crash iterations | 12,400 (fsync-fail: 1,883, kill: 4,965, kill-sync: 2,437, torn-tail: 3,115) |
| Failed iterations | **0** |
| Acknowledged writes | 1,874,061,877 |
| Lost / corrupt | **0 / 0** |
| Runs that produced no result | 0 |
| Commits tested | `4c683c5`, `de196fb` |
<!-- END:nightly -->

"Acknowledged writes" counts every `Put` that returned OK. The matrix writes a
small key set over and over, so after each restart it checks that every key
holds a value at least as new as its last acknowledged write.

SIGKILL tests *process-crash* durability: the killed process loses its
user-space buffers but the OS page cache survives. *Power-loss* durability
(writes acknowledged with `sync=true` surviving the loss of everything not
fsync'd) is tested separately by `FaultInjectionTest.SyncedWritesSurvivePowerLoss`,
which truncates every file to its last-synced length and reopens, across
flushes and compactions.

## Measurement lessons

Four things went wrong while producing these numbers. They are kept here
because the fixes are part of the methodology.

**1. The machine drifted, so sequential A/B runs were unfair.** In the first
campaign (September 2026, an earlier version of the engine) the same
configuration (YCSB-A, Zipfian, 8 threads, fix enabled) measured
**783,000 ops/s** in the first hour of the campaign, with three reps within
0.3% of each other, and **~340,000 ops/s** an hour later, with reps spread
by ±15%. The engine's own write-path metrics showed per-operation latency
barely moving (p50 8.5 → 9–11 µs) while throughput halved, and one rep's
load phase ran 9× slower than normal. That pattern is the benchmark threads
being starved by something else on the laptop (an IDE indexer was the
largest CPU consumer at the time), not the engine slowing down. The first
scaling sweep had run each variant as a block, minutes apart, so it could
not tell drift from effect. Every comparison on this page was therefore
re-measured with `bench/ab.py`, which interleaves the variants rep by rep in
alternating order. Absolute numbers from different sections were measured at
different times and should not be compared with each other; the
within-experiment ratios are the claims.

**2. The open-loop generator hid overload.** The first open-loop runs set
their rates from the throughput measured an hour earlier, when the machine
was quiet. By the time they ran, even "50%" exceeded the machine's capacity.
The generator then kept draining its backlog after the measurement window
closed, so it reported *achieved = offered* next to latencies of 6–70
**seconds**. The latencies were honest (a queue growing without bound); the
throughput was not. The fix: stop issuing at the end of the window, count
only operations that complete inside it, flag `overloaded` when completions
fall below 95% of the offered rate, and calibrate the maximum with a
closed-loop run immediately before the open-loop runs. A deliberate 110% row
now shows what overload looks like.

**3. The LevelDB comparison ran one workload five times.** `bench/ab.py` did
not pass `--workload`, so every row was workload A under a different label. The
table looked wonderful: LSM-KV "won" the read-only workload 4×. That was not
plausible against an engine that memory-maps its files, and the
configuration recorded in each result file showed why. In reality LevelDB wins
that workload clearly. `bench/report.py` now refuses a result whose recorded
workload or thread count does not match its label.

**4. Sections disagreed with each other.** In the same campaign, YCSB-A at 8
threads measured 580k ops/s in one section and 203k in the next, because the
laptop was in use. The affected sections were re-measured
(`ONLY="..." bench/run_all.sh`). Cross-checking one configuration that appears
in several sections is a cheap way to notice this.

## Credibility anchor: LevelDB 1.23, same harness, same box

LevelDB is built from source (`-DLSMKV_WITH_LEVELDB=ON`) and driven through
the same `lsmkv::DB` interface (`bench/leveldb_adapter.h`), with matching
settings: 4 MiB write buffer, 10-bit Bloom filters, 8 MiB block cache,
compression off (LSM-KV does not compress).

<!-- BEGIN:leveldb -->
| Workload | Threads | LSM-KV (ops/s) | LevelDB 1.23 (ops/s) | Ratio | LSM-KV p99 | LevelDB p99 |
|---|---:|---:|---:|---:|---:|---:|
| load | 8 | 197,388 | 59,769 | 3.30× | 95.2 µs | 301 µs |
| A | 8 | 511,694 | 178,259 | 2.87× | 48.1 µs | 182 µs |
| B | 8 | 1,164,504 | 854,819 | 1.36× | 42.5 µs | 66.6 µs |
| C | 8 | 639,485 | 1,608,046 | 0.40× | 55.0 µs | 29.2 µs |
| F | 8 | 382,386 | 124,081 | 3.08× | 94.7 µs | 373 µs |
| load | 1 | 182,626 | 296,252 | 0.62× | 9.0 µs | 7.4 µs |
| A | 1 | 198,602 | 265,185 | 0.75× | 25.0 µs | 11.8 µs |
| C | 1 | 216,013 | 528,931 | 0.41× | 14.7 µs | 5.8 µs |
<!-- END:leveldb -->

**LSM-KV wins when several threads write.** Queued writers spin briefly instead
of sleeping and insert into the memtable in parallel after group commit.
LevelDB's leader applies the whole group itself while every follower sleeps on
a condition variable, and those wake-ups are expensive on Windows. The
single-threaded rows show that this is a concurrency advantage only.

**LevelDB wins read-only workloads, and everything on one thread.**

* **Reads.** LevelDB memory-maps its table files, so a block-cache miss is a
  copy-free memory access. LSM-KV issues a positional `ReadFile`/`pread` per
  missed block, and this workload misses often (8 MiB cache, ~124 MiB of data).
  That is the most likely cause of the gap and the first thing to try next.
* **Per-operation overhead.** With no contention to win back, LSM-KV pays for
  its latency histograms and metrics on every operation, a `std::function`
  callback into the table, and a `shared_ptr` copy of the SuperVersion per
  `Get`.
* **Compaction.** LevelDB picks inputs more carefully (seek-triggered
  compactions, expanding inputs within the grandparent budget). LSM-KV takes
  all of L0 into every L0→L1 compaction, which is larger and burstier.

The exact figures depend on this machine and are reproducible with `bench/run_all.sh`.
