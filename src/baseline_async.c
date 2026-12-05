#include "bench.h"
#include <stdio.h>
#include <stdlib.h>

static void notify(Worker *worker, pthread_cond_t *condition)
{
    pthread_mutex_lock(&worker->mutex);
    pthread_cond_signal(condition);
    pthread_mutex_unlock(&worker->mutex);
}

static bool has_credit(const Request *req, size_t position)
{
    size_t consumed = atomic_load_explicit(&req->consumed, memory_order_seq_cst);
    unsigned window = atomic_load_explicit(&req->window, memory_order_relaxed);
    return position < consumed + window;
}

static void wait_credit(Worker *worker, Request *req, size_t position)
{
    uint64_t start = now_ns();
    pthread_mutex_lock(&worker->mutex);
    atomic_store_explicit(&req->waiting_credit, true, memory_order_seq_cst);
    while (!has_credit(req, position))
        pthread_cond_wait(&worker->credit, &worker->mutex);
    atomic_store_explicit(&req->waiting_credit, false, memory_order_seq_cst);
    pthread_mutex_unlock(&worker->mutex);
    req->credit_ns += now_ns() - start;
    ++req->credit_waits;
}

static void *copy_worker(void *arg)
{
    Worker *worker = arg;
    pthread_mutex_lock(&worker->mutex);
    for (;;) {
        while (!worker->pending && !worker->setting_cpu && !worker->stopping)
            pthread_cond_wait(&worker->queued, &worker->mutex);
        if (worker->stopping)
            break;

        if (worker->setting_cpu) {
            worker->affinity_error = bind_cpu(worker->pinned_cpu);
            worker->setting_cpu = false;
            pthread_cond_signal(&worker->finished);
            continue;
        }

        Request *req = worker->pending;
        worker->pending = NULL;
        pthread_mutex_unlock(&worker->mutex);
        uint64_t cpu_start = thread_ns();
        req->worker_start = now_ns();

        for (size_t i = 0; i < req->count; ++i) {
            if (req->bounded && !has_credit(req, i))
                wait_credit(worker, req, i);

            size_t id = req->order[i];
            size_t offset = id * req->segment;
            req->copy(req->dst + offset, req->src + offset, segment_bytes(req, id));
            // The prefix is in consumer demand order. Sequential consistency
            // also closes the race between waiter registration and publication.
            atomic_store_explicit(&req->ready, i + 1, memory_order_seq_cst);
            if (atomic_load_explicit(&req->waiting_ready, memory_order_seq_cst))
                notify(worker, &worker->ready);
        }

        req->copy_end = now_ns();
        req->worker_cpu = thread_ns() - cpu_start;
        pthread_mutex_lock(&worker->mutex);
        worker->busy = false;
        pthread_cond_signal(&worker->finished);
    }
    pthread_mutex_unlock(&worker->mutex);
    return NULL;
}

void worker_init(Worker *worker)
{
    pthread_mutex_init(&worker->mutex, NULL);
    pthread_cond_init(&worker->queued, NULL);
    pthread_cond_init(&worker->ready, NULL);
    pthread_cond_init(&worker->credit, NULL);
    pthread_cond_init(&worker->finished, NULL);
    worker->pinned_cpu = -1;
    if (pthread_create(&worker->thread, NULL, copy_worker, worker)) {
        fputs("unable to start copy worker\n", stderr);
        exit(EXIT_FAILURE);
    }
}

void worker_destroy(Worker *worker)
{
    pthread_mutex_lock(&worker->mutex);
    worker->stopping = true;
    pthread_cond_signal(&worker->queued);
    pthread_mutex_unlock(&worker->mutex);
    pthread_join(worker->thread, NULL);
    pthread_cond_destroy(&worker->finished);
    pthread_cond_destroy(&worker->credit);
    pthread_cond_destroy(&worker->ready);
    pthread_cond_destroy(&worker->queued);
    pthread_mutex_destroy(&worker->mutex);
}

int worker_set_cpu(Worker *worker, int cpu)
{
    pthread_mutex_lock(&worker->mutex);
    if (worker->pinned_cpu != cpu) {
        worker->pinned_cpu = cpu;
        worker->setting_cpu = true;
        pthread_cond_signal(&worker->queued);
        while (worker->setting_cpu)
            pthread_cond_wait(&worker->finished, &worker->mutex);
    }
    int error = worker->affinity_error;
    pthread_mutex_unlock(&worker->mutex);
    return error;
}

void worker_submit(Worker *worker, Request *req)
{
    pthread_mutex_lock(&worker->mutex);
    worker->busy = true;
    worker->pending = req;
    pthread_cond_signal(&worker->queued);
    pthread_mutex_unlock(&worker->mutex);
}

void worker_join_request(Worker *worker)
{
    pthread_mutex_lock(&worker->mutex);
    while (worker->busy)
        pthread_cond_wait(&worker->finished, &worker->mutex);
    pthread_mutex_unlock(&worker->mutex);
}

uint64_t wait_segment(Worker *worker, Request *req, size_t position, bool *starved)
{
    *starved = atomic_load_explicit(&req->ready, memory_order_acquire) <= position;
    if (!*starved)
        return 0;
    uint64_t start = now_ns();
    for (unsigned attempt = 0; attempt < 64; ++attempt) {
        if (atomic_load_explicit(&req->ready, memory_order_acquire) > position)
            return now_ns() - start;
    }

    pthread_mutex_lock(&worker->mutex);
    atomic_store_explicit(&req->waiting_ready, true, memory_order_seq_cst);
    while (atomic_load_explicit(&req->ready, memory_order_seq_cst) <= position)
        pthread_cond_wait(&worker->ready, &worker->mutex);
    atomic_store_explicit(&req->waiting_ready, false, memory_order_seq_cst);
    pthread_mutex_unlock(&worker->mutex);
    return now_ns() - start;
}

void release_credit(Worker *worker, Request *req, size_t count)
{
    atomic_store_explicit(&req->consumed, count, memory_order_seq_cst);
    if (atomic_load_explicit(&req->waiting_credit, memory_order_seq_cst))
        notify(worker, &worker->credit);
}
