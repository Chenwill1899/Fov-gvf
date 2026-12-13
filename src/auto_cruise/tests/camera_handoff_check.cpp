// Link with -Wl,--wrap=sem_wait. Only this test gates worker wake-ups.
#include "new_controller/depth_camera_workers.hpp"
#include <csignal>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <unistd.h>

namespace {
using namespace ego4p0;

void check(bool ok, const char *message) {
  if (!ok) {
    std::fprintf(stderr, "camera handoff: %s\n", message);
    std::_Exit(1);  // A failing test can still have a worker parked.
  }
}

int worker_id() {
  char name[16]{};
  check(pthread_getname_np(pthread_self(), name, sizeof(name)) == 0, "cannot read thread name");
  if (std::strncmp(name, "depth_cam", 9) || name[9] < '0' || name[9] > '3' || name[10]) return -1;
  return name[9] - '0';
}

struct Failure { uint32_t phase; };
constexpr int fail_first = 4;

struct Probe {
  std::mutex mutex;
  std::condition_variable changed;
  const std::thread::id coordinator = std::this_thread::get_id();
  int blocked = -1, fail_camera = -1;
  bool parked = false, published = false, require_all_workers = false;
  unsigned finished = 0, workers = 0;
  uint32_t phase = 0;
  std::array<DepthFrame, 2> frames;

  void before_wait() {
    std::unique_lock<std::mutex> lock(mutex);
    if (std::this_thread::get_id() == coordinator) {
      // At the first completion wait all four ready tokens have been posted.
      // Don't let a no-op callback finish before the last token is issued.
      published = true;
      changed.notify_all();
    } else if (blocked >= 0 && worker_id() == blocked) {
      parked = true;
      changed.notify_all();
      changed.wait(lock, [this] { return blocked < 0; });
      parked = false;
      changed.notify_all();
    }
  }

  static void task(void *owner, uint32_t camera, uint32_t serial, DepthFrame &frame) {
    auto &p = *static_cast<Probe *>(owner);
    const int worker = worker_id();
    std::unique_lock<std::mutex> lock(p.mutex);
    check(worker >= 0 && worker != p.blocked, "unexpected executor");
    check(serial == p.phase && &frame == &p.frames[serial % 2] && frame.sequence == serial,
          "stale frame or phase");
    p.workers |= 1u << worker;
    p.changed.notify_all();
    p.changed.wait(lock, [&] { return p.published && (!p.require_all_workers || p.workers == 15); });
    check(camera < 4 && !(p.finished & (1u << camera)), "duplicate or invalid camera");
    const bool fail = p.fail_camera == int(camera) || (p.fail_camera == fail_first && !p.finished);
    p.finished |= 1u << camera;
    if (fail) throw Failure{serial};
  }

  void run(CameraWorkerPool &pool, int failure = -1, bool rendezvous = false) {
    {
      std::lock_guard<std::mutex> lock(mutex);
      published = false;
      finished = workers = 0;
      fail_camera = failure;
      require_all_workers = rendezvous;
      ++phase;
      frames[phase % 2].sequence = phase;
    }
    bool threw = false;
    try { pool.run(frames[phase % 2], phase); }
    catch (const Failure &e) {
      check(e.phase == phase, "stale exception");
      threw = true;
    }
    std::lock_guard<std::mutex> lock(mutex);
    check(threw == (failure >= 0), "missing or unexpected exception");
    check(finished == 15, "returned or rethrew before all four cameras finished");
    check(blocked < 0 || (parked && !(workers & (1u << blocked))), "parked worker ran a task");
  }
} probe;
}  // namespace

extern "C" int __real_sem_wait(sem_t *);
extern "C" int __wrap_sem_wait(sem_t *sem) {
  probe.before_wait();
  return __real_sem_wait(sem);
}

int main() try {
  // Deadlock guard only. All correctness checks use events, never latency.
  std::signal(SIGALRM, [](int) {
    constexpr char message[] = "camera handoff timed out\n";
    const auto ignored = write(STDERR_FILENO, message, sizeof(message) - 1);
    (void)ignored;
    _exit(2);
  });
  alarm(15);
  CameraWorkerPool pool;
  for (int camera = 0; camera < 4; ++camera) {
    for (int count : {1, 32}) {
      probe.blocked = camera;  // Between stop and start there are no workers.
      pool.start(0, &probe, Probe::task);
      std::unique_lock<std::mutex> lock(probe.mutex);
      probe.changed.wait(lock, [] { return probe.parked; });
      lock.unlock();
      for (int i = 0; i < count; ++i)
        probe.run(pool, i == 5 ? fail_first : i == 15 ? camera : -1);
      lock.lock();
      probe.blocked = -1;
      probe.changed.notify_all();
      probe.changed.wait(lock, [] { return !probe.parked; });
      lock.unlock();
      probe.run(pool, -1, true);  // All four workers must participate after release.
      for (int i = 0; i < 16; ++i) probe.run(pool);
      pool.stop();
    }
  }
  alarm(0);
  std::printf("camera handoff passed: %u groups, 8 starts, 8 injected exceptions\n", probe.phase);
  return 0;
} catch (const std::exception &e) {
  std::fprintf(stderr, "camera handoff: %s\n", e.what());
  return 1;
}
