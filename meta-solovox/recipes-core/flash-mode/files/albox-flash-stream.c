#define _POSIX_C_SOURCE 200809L

#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <math.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

#define STREAM_BUF_SIZE 65536U
#define DEFAULT_IMAGE_SIZE 1073741824ULL
#define DEFAULT_INTERVAL_SEC 10.0

static int write_all(int fd, const unsigned char *buf, size_t len)
{
	size_t off = 0;

	while (off < len) {
		ssize_t w = write(fd, buf + off, len - off);
		if (w < 0) {
			if (errno == EINTR)
				continue;
			return -1;
		}
		if (w == 0) {
			errno = EIO;
			return -1;
		}
		off += (size_t)w;
	}
	return 0;
}

static int parse_u64_env(const char *name, uint64_t defval, uint64_t *out)
{
	const char *val = getenv(name);
	char *end = NULL;
	unsigned long long parsed;

	if (!val || !*val) {
		*out = defval;
		return 0;
	}
	if (val[0] < '0' || val[0] > '9')
		return -1;
	errno = 0;
	parsed = strtoull(val, &end, 10);
	if (errno != 0 || !end || *end != '\0' || parsed == 0)
		return -1;
	*out = (uint64_t)parsed;
	return 0;
}

static int parse_interval_env(const char *name, double defval, double *out)
{
	const char *val = getenv(name);
	char *end = NULL;
	double parsed;

	if (!val || !*val) {
		*out = defval;
		return 0;
	}
	errno = 0;
	parsed = strtod(val, &end);
	if (errno != 0 || !end || *end != '\0' || !isfinite(parsed) || parsed <= 0.0)
		return -1;
	*out = parsed;
	return 0;
}

static struct timespec timespec_add(struct timespec ts, double seconds)
{
	time_t whole = (time_t)seconds;
	long frac = (long)((seconds - (double)whole) * 1000000000.0 + 0.5);

	ts.tv_sec += whole;
	ts.tv_nsec += frac;
	if (ts.tv_nsec >= 1000000000L) {
		ts.tv_sec += 1;
		ts.tv_nsec -= 1000000000L;
	}
	return ts;
}

static int timespec_ge(struct timespec a, struct timespec b)
{
	if (a.tv_sec != b.tv_sec)
		return a.tv_sec > b.tv_sec;
	return a.tv_nsec >= b.tv_nsec;
}

static void emit_progress(uint64_t written, uint64_t expected,
			  const struct timespec *start,
			  const struct timespec *now)
{
	char line[160];
	double elapsed;
	uint64_t pct;
	int n;

	elapsed = (double)(now->tv_sec - start->tv_sec) +
		  (double)(now->tv_nsec - start->tv_nsec) / 1000000000.0;
	if (elapsed < 0.0)
		elapsed = 0.0;
	if (written >= expected) {
		pct = 100;
	} else if (written <= UINT64_MAX / 100ULL) {
		pct = (written * 100ULL) / expected;
	} else {
		pct = (uint64_t)(((double)written * 100.0) / (double)expected);
	}
	n = snprintf(line, sizeof(line),
		     "WRITE: progress %llu/%llu (%llu%%) elapsed=%.1fs\n",
		     (unsigned long long)written,
		     (unsigned long long)expected,
		     (unsigned long long)pct,
		     elapsed);
	if (n > 0 && (size_t)n < sizeof(line))
		(void)write_all(STDERR_FILENO, (const unsigned char *)line, (size_t)n);
}

static int write_bytes_file(const char *path, uint64_t total_bytes)
{
	char buf[64];
	int fd;
	int n;

	n = snprintf(buf, sizeof(buf), "%llu\n", (unsigned long long)total_bytes);
	if (n <= 0 || (size_t)n >= sizeof(buf)) {
		errno = EOVERFLOW;
		return -1;
	}
	do {
		fd = open(path, O_WRONLY | O_CREAT | O_TRUNC, 0644);
	} while (fd < 0 && errno == EINTR);
	if (fd < 0)
		return -1;
	if (write_all(fd, (const unsigned char *)buf, (size_t)n) != 0) {
		int saved = errno;
		(void)close(fd);
		errno = saved;
		return -1;
	}
	if (close(fd) != 0)
		return -1;
	return 0;
}

int main(int argc, char **argv)
{
	static unsigned char buf[STREAM_BUF_SIZE];
	struct timespec start_ts, now_ts, next_report;
	uint64_t expected_size = DEFAULT_IMAGE_SIZE;
	uint64_t total_bytes = 0;
	double interval_sec = DEFAULT_INTERVAL_SEC;
	const char *bytes_path;

	if (argc != 2 || !argv[1][0]) {
		fprintf(stderr, "usage: %s <stream-bytes-file>\n", argc > 0 ? argv[0] : "albox-flash-stream");
		return 2;
	}
	bytes_path = argv[1];

	if (parse_u64_env("ALBOX_IMAGE_SIZE", DEFAULT_IMAGE_SIZE, &expected_size) != 0) {
		fprintf(stderr, "albox-flash-stream: invalid ALBOX_IMAGE_SIZE\n");
		return 2;
	}
	if (parse_interval_env("ALBOX_PROGRESS_INTERVAL", DEFAULT_INTERVAL_SEC, &interval_sec) != 0) {
		fprintf(stderr, "albox-flash-stream: invalid ALBOX_PROGRESS_INTERVAL\n");
		return 2;
	}

	if (signal(SIGPIPE, SIG_IGN) == SIG_ERR) {
		perror("albox-flash-stream: signal");
		return 1;
	}

	if (clock_gettime(CLOCK_MONOTONIC, &start_ts) != 0) {
		perror("albox-flash-stream: clock_gettime");
		return 1;
	}
	next_report = timespec_add(start_ts, interval_sec);

	for (;;) {
		ssize_t r = read(STDIN_FILENO, buf, sizeof(buf));
		if (r < 0) {
			if (errno == EINTR)
				continue;
			perror("albox-flash-stream: read");
			return 1;
		}
		if (r == 0)
			break;

		if (write_all(STDOUT_FILENO, buf, (size_t)r) != 0) {
			perror("albox-flash-stream: write");
			return 1;
		}
		total_bytes += (uint64_t)r;

		if (clock_gettime(CLOCK_MONOTONIC, &now_ts) == 0 && timespec_ge(now_ts, next_report)) {
			emit_progress(total_bytes, expected_size, &start_ts, &now_ts);
			while (timespec_ge(now_ts, next_report))
				next_report = timespec_add(next_report, interval_sec);
		}
	}

	if (write_bytes_file(bytes_path, total_bytes) != 0) {
		perror("albox-flash-stream: stream.bytes");
		return 1;
	}
	if (clock_gettime(CLOCK_MONOTONIC, &now_ts) != 0)
		now_ts = start_ts;
	emit_progress(total_bytes, expected_size, &start_ts, &now_ts);
	return 0;
}
