#include "bench.h"
#include <string.h>

#if defined(__x86_64__)
#include <emmintrin.h>
#endif

#if defined(__aarch64__)
static inline void copy_pair(unsigned char *dst, const unsigned char *src, bool hint)
{
    uint64_t a, b;
    if (hint) {
        __asm__ volatile("ldp %0, %1, [%2]\n\tstnp %0, %1, [%3]"
                         : "=&r"(a), "=&r"(b) : "r"(src), "r"(dst) : "memory");
    } else {
        __asm__ volatile("ldp %0, %1, [%2]\n\tstp %0, %1, [%3]"
                         : "=&r"(a), "=&r"(b) : "r"(src), "r"(dst) : "memory");
    }
}
#elif defined(__x86_64__)
static inline void copy_pair(unsigned char *dst, const unsigned char *src, bool hint)
{
    __m128i data = _mm_loadu_si128((const __m128i_u *)src);
    if (hint)
        _mm_stream_si128((__m128i *)dst, data);
    else
        _mm_store_si128((__m128i *)dst, data);
}
#endif

#if defined(__aarch64__) || defined(__x86_64__)
static inline void explicit_copy(unsigned char *dst, const unsigned char *src,
                                 size_t bytes, bool hint)
{
    size_t head = (-(uintptr_t)dst) & 15;
    if (head > bytes)
        head = bytes;
    if (head != 0)
        memcpy(dst, src, head);
    // Keep identical arithmetic and load instructions in both explicit kernels.
    size_t i = head;
    for (; bytes - i >= 64; i += 64) {
        copy_pair(dst + i, src + i, hint);
        copy_pair(dst + i + 16, src + i + 16, hint);
        copy_pair(dst + i + 32, src + i + 32, hint);
        copy_pair(dst + i + 48, src + i + 48, hint);
    }
    for (; bytes - i >= 16; i += 16)
        copy_pair(dst + i, src + i, hint);
    if (bytes != i)
        memcpy(dst + i, src + i, bytes - i);
#if defined(__aarch64__)
    __asm__ volatile("dmb ishst" ::: "memory");
#else
    _mm_sfence();
#endif
}

static void temporal_copy(unsigned char *dst, const unsigned char *src, size_t bytes)
{
    explicit_copy(dst, src, bytes, false);
}

static void non_temporal_copy(unsigned char *dst, const unsigned char *src, size_t bytes)
{
    explicit_copy(dst, src, bytes, true);
}
#endif

copy_fn copy_function(int kind)
{
    switch (kind) {
#if defined(__aarch64__) || defined(__x86_64__)
    case TEMPORAL_COPY: return temporal_copy;
    case NT_COPY: return non_temporal_copy;
#endif
    case LIBC_COPY: return sync_copy;
    default: return NULL;
    }
}

const char *nt_backend(void)
{
#if defined(__aarch64__)
    return "aarch64_stnp_hint";
#elif defined(__x86_64__)
    return "x86_64_sse2_stream_store";
#else
    return "UNSUPPORTED";
#endif
}
