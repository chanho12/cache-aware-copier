CC ?= cc
CPPFLAGS += -Iinclude -D_POSIX_C_SOURCE=200809L -D_GNU_SOURCE -D_DARWIN_C_SOURCE
CFLAGS ?= -O3 -g
CFLAGS += -std=c11 -Wall -Wextra -Wpedantic -Werror
LDLIBS += -pthread
SRC := $(wildcard src/*.c)

.PHONY: all check sanitize tsan
all: build/copier_bench

build:
	mkdir -p $@

build/copier_bench: $(SRC) include/bench.h | build
	$(CC) $(CPPFLAGS) $(CFLAGS) $(SRC) $(LDLIBS) -o $@

build/copier_asan: $(SRC) include/bench.h | build
	$(CC) $(CPPFLAGS) $(CFLAGS) -O1 -fsanitize=address,undefined -fno-sanitize-recover=all $(SRC) $(LDLIBS) -o $@

build/copier_tsan: $(SRC) include/bench.h | build
	$(CC) $(CPPFLAGS) $(CFLAGS) -O1 -fsanitize=thread $(SRC) $(LDLIBS) -o $@

check: build/copier_bench
	python3 tests/correctness.py build/copier_bench

sanitize: build/copier_asan
	python3 tests/correctness.py build/copier_asan

tsan: build/copier_tsan
	python3 tests/correctness.py build/copier_tsan
