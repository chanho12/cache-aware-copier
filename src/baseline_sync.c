#include <stddef.h>
#include <string.h>

void sync_copy(unsigned char *dst, const unsigned char *src, size_t bytes)
{
    memcpy(dst, src, bytes);
}
