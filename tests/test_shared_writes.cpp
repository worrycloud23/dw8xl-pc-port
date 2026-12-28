#include <cassert>
#include <cstdint>
#include <random>
#include <vector>
#include "video_core/buffer_cache/shared_writes.h"

int main() {
    VideoCore::SharedWrites writes;
    assert(!writes.Pending(0, ~0ull, 0));
    writes.Note(0x1000, 0x1000, 5, 0);
    assert(writes.Pending(0x1fff, 1, 4));
    assert(!writes.Pending(0x1fff, 1, 5)); // the GPU is past it
    assert(!writes.Pending(0x2000, 0x100, 4));
    assert(!writes.Pending(0xf00, 0x100, 4));
    assert(writes.Pending(0xf00, 0x101, 4));
    // A newer write inside an older one splits it.
    writes.Note(0x1400, 0x100, 7, 4);
    assert(writes.Size() == 3);
    assert(writes.Pending(0x1400, 0x100, 6) && !writes.Pending(0x1000, 0x400, 6));
    assert(!writes.Pending(0x1500, 0xb00, 6) && writes.Pending(0x1500, 0xb00, 4));
    writes.Note(0x0, 0x3000, 8, 4);
    assert(writes.Size() == 1);
    writes.Note(0x0, 0, 9, 4);
    assert(writes.Size() == 1);

    // Against a plain array of the newest tick per byte.
    VideoCore::SharedWrites fuzzed;
    std::vector<std::uint64_t> model(4096);
    std::mt19937 random{1};
    std::uint64_t tick = 1, gpu = 0;
    for (int i = 0; i < 200000; ++i) {
        const std::uint64_t begin = random() % 4000, size = 1 + random() % 96;
        if (random() % 3 == 0) {
            fuzzed.Note(begin, size, tick, gpu);
            std::fill_n(model.begin() + std::ptrdiff_t(begin), size, tick);
        } else {
            bool pending = false;
            for (std::uint64_t at = begin; at < begin + size; ++at) {
                pending |= model[at] > gpu;
            }
            assert(fuzzed.Pending(begin, size, gpu) == pending);
        }
        tick += random() % 16 == 0;
        gpu = std::max<std::uint64_t>(gpu, tick - std::min<std::uint64_t>(tick, random() % 24));
        gpu = std::min(gpu, tick - 1);
    }
    // Finished writes do not pile up.
    VideoCore::SharedWrites many;
    for (std::uint64_t i = 0; i < 10000; ++i) {
        many.Note(i * 64, 32, i + 1, i);
    }
    assert(many.Size() <= 512);
}
