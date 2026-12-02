#define _POSIX_C_SOURCE 200809L
#define _FILE_OFFSET_BITS 64

#include <ctype.h>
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
#define WRITER_BLOCK_SIZE 4096U
#define DEFAULT_INTERVAL_SEC 10.0

struct sha256_ctx {
	uint32_t h[8];
	uint64_t length;
	unsigned char block[64];
	size_t used;
};

struct range {
	uint64_t first;
	uint64_t last;
	unsigned char expected[32];
	unsigned char digest[32];
	struct sha256_ctx ctx;
	int active;
};

static const uint32_t sha256_k[64] = {
	0x428a2f98U, 0x71374491U, 0xb5c0fbcfU, 0xe9b5dba5U,
	0x3956c25bU, 0x59f111f1U, 0x923f82a4U, 0xab1c5ed5U,
	0xd807aa98U, 0x12835b01U, 0x243185beU, 0x550c7dc3U,
	0x72be5d74U, 0x80deb1feU, 0x9bdc06a7U, 0xc19bf174U,
	0xe49b69c1U, 0xefbe4786U, 0x0fc19dc6U, 0x240ca1ccU,
	0x2de92c6fU, 0x4a7484aaU, 0x5cb0a9dcU, 0x76f988daU,
	0x983e5152U, 0xa831c66dU, 0xb00327c8U, 0xbf597fc7U,
	0xc6e00bf3U, 0xd5a79147U, 0x06ca6351U, 0x14292967U,
	0x27b70a85U, 0x2e1b2138U, 0x4d2c6dfcU, 0x53380d13U,
	0x650a7354U, 0x766a0abbU, 0x81c2c92eU, 0x92722c85U,
	0xa2bfe8a1U, 0xa81a664bU, 0xc24b8b70U, 0xc76c51a3U,
	0xd192e819U, 0xd6990624U, 0xf40e3585U, 0x106aa070U,
	0x19a4c116U, 0x1e376c08U, 0x2748774cU, 0x34b0bcb5U,
	0x391c0cb3U, 0x4ed8aa4aU, 0x5b9cca4fU, 0x682e6ff3U,
	0x748f82eeU, 0x78a5636fU, 0x84c87814U, 0x8cc70208U,
	0x90befffaU, 0xa4506cebU, 0xbef9a3f7U, 0xc67178f2U
};

static uint32_t rotr32(uint32_t value, unsigned int bits)
{
	return (value >> bits) | (value << (32U - bits));
}

static uint32_t read_be32(const unsigned char *p)
{
	return ((uint32_t)p[0] << 24) | ((uint32_t)p[1] << 16) |
	       ((uint32_t)p[2] << 8) | (uint32_t)p[3];
}

static void write_be64(unsigned char *p, uint64_t value)
{
	int i;

	for (i = 7; i >= 0; i--) {
		p[i] = (unsigned char)(value & 0xffU);
		value >>= 8;
	}
}

static void sha256_compress(struct sha256_ctx *ctx, const unsigned char *block)
{
	uint32_t words[64];
	uint32_t a, b, c, d, e, f, g, h;
	unsigned int i;

	for (i = 0; i < 16; i++)
		words[i] = read_be32(block + i * 4);
	for (i = 16; i < 64; i++) {
		uint32_t s0 = rotr32(words[i - 15], 7) ^ rotr32(words[i - 15], 18) ^ (words[i - 15] >> 3);
		uint32_t s1 = rotr32(words[i - 2], 17) ^ rotr32(words[i - 2], 19) ^ (words[i - 2] >> 10);
		words[i] = words[i - 16] + s0 + words[i - 7] + s1;
	}

	a = ctx->h[0]; b = ctx->h[1]; c = ctx->h[2]; d = ctx->h[3];
	e = ctx->h[4]; f = ctx->h[5]; g = ctx->h[6]; h = ctx->h[7];
	for (i = 0; i < 64; i++) {
		uint32_t s1 = rotr32(e, 6) ^ rotr32(e, 11) ^ rotr32(e, 25);
		uint32_t choice = (e & f) ^ ((~e) & g);
		uint32_t t1 = h + s1 + choice + sha256_k[i] + words[i];
		uint32_t s0 = rotr32(a, 2) ^ rotr32(a, 13) ^ rotr32(a, 22);
		uint32_t majority = (a & b) ^ (a & c) ^ (b & c);
		uint32_t t2 = s0 + majority;
		h = g; g = f; f = e; e = d + t1;
		d = c; c = b; b = a; a = t1 + t2;
	}
	ctx->h[0] += a; ctx->h[1] += b; ctx->h[2] += c; ctx->h[3] += d;
	ctx->h[4] += e; ctx->h[5] += f; ctx->h[6] += g; ctx->h[7] += h;
}

static void sha256_init(struct sha256_ctx *ctx)
{
	ctx->h[0] = 0x6a09e667U; ctx->h[1] = 0xbb67ae85U;
	ctx->h[2] = 0x3c6ef372U; ctx->h[3] = 0xa54ff53aU;
	ctx->h[4] = 0x510e527fU; ctx->h[5] = 0x9b05688cU;
	ctx->h[6] = 0x1f83d9abU; ctx->h[7] = 0x5be0cd19U;
	ctx->length = 0;
	ctx->used = 0;
}

static void sha256_update(struct sha256_ctx *ctx, const unsigned char *data, size_t len)
{
	size_t i;

	ctx->length += (uint64_t)len;
	if (ctx->used > 0) {
		size_t space = sizeof(ctx->block) - ctx->used;
		size_t take = len < space ? len : space;
		memcpy(ctx->block + ctx->used, data, take);
		ctx->used += take;
		data += take;
		len -= take;
		if (ctx->used == sizeof(ctx->block)) {
			sha256_compress(ctx, ctx->block);
			ctx->used = 0;
		}
	}
	for (i = 0; i + sizeof(ctx->block) <= len; i += sizeof(ctx->block))
		sha256_compress(ctx, data + i);
	if (i < len) {
		memcpy(ctx->block, data + i, len - i);
		ctx->used = len - i;
	}
}

static void sha256_final(struct sha256_ctx *ctx, unsigned char digest[32])
{
	uint64_t bits = ctx->length * 8U;
	unsigned char tail[128];
	size_t pad;
	unsigned int i;

	memset(tail, 0, sizeof(tail));
	tail[0] = 0x80;
	pad = ctx->used < 56 ? 56 - ctx->used : 120 - ctx->used;
	sha256_update(ctx, tail, pad);
	write_be64(tail + 56, bits);
	sha256_update(ctx, tail + 56, 8);
	for (i = 0; i < 8; i++) {
		digest[i * 4] = (unsigned char)(ctx->h[i] >> 24);
		digest[i * 4 + 1] = (unsigned char)(ctx->h[i] >> 16);
		digest[i * 4 + 2] = (unsigned char)(ctx->h[i] >> 8);
		digest[i * 4 + 3] = (unsigned char)ctx->h[i];
	}
}

static void digest_text(const unsigned char digest[32], char text[65])
{
	static const char digits[] = "0123456789abcdef";
	unsigned int i;

	for (i = 0; i < 32; i++) {
		text[i * 2] = digits[digest[i] >> 4];
		text[i * 2 + 1] = digits[digest[i] & 0x0fU];
	}
	text[64] = '\0';
}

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

static int write_all_at(int fd, const unsigned char *buf, size_t len, uint64_t offset)
{
	size_t off = 0;

	while (off < len) {
		ssize_t w = pwrite(fd, buf + off, len - off, (off_t)(offset + off));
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

static int parse_u64_env(const char *name, uint64_t *out)
{
	const char *val = getenv(name);
	char *end = NULL;
	unsigned long long parsed;

	if (!val || !*val)
		return -1;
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

static int hex_digest(const char *text, unsigned char digest[32])
{
	unsigned int i;

	if (strlen(text) != 64)
		return -1;
	for (i = 0; i < 32; i++) {
		char pair[3];
		unsigned int value;
		char *end = NULL;

		pair[0] = text[i * 2];
		pair[1] = text[i * 2 + 1];
		pair[2] = '\0';
		if (!isxdigit((unsigned char)pair[0]) || !isxdigit((unsigned char)pair[1]))
			return -1;
		errno = 0;
		value = (unsigned int)strtoul(pair, &end, 16);
		if (errno != 0 || !end || *end != '\0')
			return -1;
		digest[i] = (unsigned char)value;
	}
	return 0;
}

static int parse_ranges(const char *path, uint64_t blocks, uint64_t want_mapped,
			struct range **out, size_t *out_count, uint64_t *out_mapped)
{
	struct range *ranges = NULL;
	size_t count = 0;
	size_t allocated = 0;
	uint64_t mapped = 0;
	uint64_t previous = 0;
	int first_line = 1;
	char line[512];
	FILE *file;

	file = fopen(path, "r");
	if (!file) {
		perror("albox-flash-stream: ranges");
		return -1;
	}
	while (fgets(line, sizeof(line), file)) {
		unsigned long long first, last;
		char checksum[65];
		unsigned char expected[32];
		struct range *current;

		if (strchr(line, '\n') == NULL && !feof(file)) {
			fclose(file);
			free(ranges);
			fprintf(stderr, "albox-flash-stream: range line too long\n");
			return -1;
		}
		if (sscanf(line, "%llu %llu %64s", &first, &last, checksum) != 3 ||
		    hex_digest(checksum, expected) != 0 ||
		    first > last || last >= blocks || (!first_line && first <= previous)) {
			fclose(file);
			free(ranges);
			fprintf(stderr, "albox-flash-stream: malformed or unordered range\n");
			return -1;
		}
		if (count == allocated) {
			size_t next = allocated ? allocated * 2 : 16;
			struct range *grown = realloc(ranges, next * sizeof(*grown));
			if (!grown) {
				fclose(file);
				free(ranges);
				perror("albox-flash-stream: realloc");
				return -1;
			}
			ranges = grown;
			allocated = next;
		}
		current = &ranges[count++];
		current->first = (uint64_t)first;
		current->last = (uint64_t)last;
		memcpy(current->expected, expected, sizeof(expected));
		memset(current->digest, 0, sizeof(current->digest));
		sha256_init(&current->ctx);
		current->active = 0;
		mapped += current->last - current->first + 1;
		previous = current->last;
		first_line = 0;
	}
	if (ferror(file)) {
		fclose(file);
		free(ranges);
		perror("albox-flash-stream: ranges read");
		return -1;
	}
	fclose(file);
	if (count == 0 || (want_mapped && mapped != want_mapped)) {
		free(ranges);
		fprintf(stderr, "albox-flash-stream: mapped block count mismatch\n");
		return -1;
	}
	*out = ranges;
	*out_count = count;
	*out_mapped = mapped;
	return 0;
}

static int legacy_stream(const char *bytes_path, uint64_t expected_size, double interval_sec)
{
	static unsigned char buf[STREAM_BUF_SIZE];
	struct timespec start_ts, now_ts, next_report;
	uint64_t total_bytes = 0;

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
		ssize_t got = read(STDIN_FILENO, buf, sizeof(buf));

		if (got < 0) {
			if (errno == EINTR)
				continue;
			perror("albox-flash-stream: read");
			return 1;
		}
		if (got == 0)
			break;
		if (write_all(STDOUT_FILENO, buf, (size_t)got) != 0) {
			perror("albox-flash-stream: write");
			return 1;
		}
		total_bytes += (uint64_t)got;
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

static void finish_range(struct range *range)
{
	char want[65];
	char actual[65];

	if (!range->active)
		return;
	sha256_final(&range->ctx, range->digest);
	if (memcmp(range->digest, range->expected, 32) != 0) {
		digest_text(range->expected, want);
		digest_text(range->digest, actual);
		fprintf(stderr,
			"albox-flash-stream: range %llu-%llu checksum expected=%s actual=%s\n",
			(unsigned long long)range->first, (unsigned long long)range->last, want, actual);
		errno = EIO;
		return;
	}
	range->active = 0;
}

static int mapped_stream(const char *bytes_path, const char *ranges_path,
			 const char *target_path, const char *mapped_path,
			 uint64_t expected_size, uint64_t want_mapped, double interval_sec)
{
	static unsigned char buf[STREAM_BUF_SIZE];
	struct timespec start_ts, now_ts, next_report;
	struct range *ranges = NULL;
	size_t count = 0;
	size_t index = 0;
	uint64_t mapped_blocks = 0;
	uint64_t total_bytes = 0;
	uint64_t output_bytes = 0;
	uint64_t next_sync = 32ULL * 1024 * 1024;
	int fd = -1;
	int rc = 1;
	int saved;

	if (expected_size % WRITER_BLOCK_SIZE != 0) {
		fprintf(stderr, "albox-flash-stream: image size is not block aligned\n");
		return 2;
	}
	if (parse_ranges(ranges_path, expected_size / WRITER_BLOCK_SIZE,
			 want_mapped, &ranges, &count, &mapped_blocks) != 0)
		return 1;
	fd = open(target_path, O_WRONLY);
	if (fd < 0) {
		perror("albox-flash-stream: target");
		free(ranges);
		return 1;
	}
	if (signal(SIGPIPE, SIG_IGN) == SIG_ERR) {
		perror("albox-flash-stream: signal");
		goto done;
	}
	if (clock_gettime(CLOCK_MONOTONIC, &start_ts) != 0) {
		perror("albox-flash-stream: clock_gettime");
		goto done;
	}
	next_report = timespec_add(start_ts, interval_sec);

	for (;;) {
		ssize_t got = read(STDIN_FILENO, buf, sizeof(buf));
		size_t off;

		if (got < 0) {
			if (errno == EINTR)
				continue;
			perror("albox-flash-stream: read");
			goto done;
		}
		if (got == 0)
			break;
		off = 0;
		while (off < (size_t)got) {
			uint64_t position = total_bytes + (uint64_t)off;
			size_t available = (size_t)got - off;
			size_t take;
			uint64_t range_start;
			uint64_t range_end;

			if (position >= expected_size) {
				fprintf(stderr, "albox-flash-stream: overlong stream at %llu expected=%llu\n",
					(unsigned long long)position, (unsigned long long)expected_size);
				goto done;
			}
			while (index < count &&
			       position >= (ranges[index].last + 1) * WRITER_BLOCK_SIZE) {
				finish_range(&ranges[index]);
				if (ranges[index].active) {
					rc = 1;
					goto done;
				}
				index++;
			}
			if (index >= count) {
				off = (size_t)got;
				continue;
			}
			take = available < WRITER_BLOCK_SIZE - position % WRITER_BLOCK_SIZE
				? available : (size_t)(WRITER_BLOCK_SIZE - position % WRITER_BLOCK_SIZE);
			range_start = ranges[index].first * WRITER_BLOCK_SIZE;
			range_end = (ranges[index].last + 1) * WRITER_BLOCK_SIZE;
			if ((uint64_t)take > range_end - position)
				take = (size_t)(range_end - position);
			if (position < range_start) {
				uint64_t hole = range_start - position;
				if ((uint64_t)take > hole)
					take = (size_t)hole;
			} else {
				if (!ranges[index].active) {
					sha256_init(&ranges[index].ctx);
					ranges[index].active = 1;
				}
				if (write_all_at(fd, buf + off, take, position) != 0) {
					perror("albox-flash-stream: pwrite");
					goto done;
				}
				sha256_update(&ranges[index].ctx, buf + off, take);
				output_bytes += (uint64_t)take;
				if (output_bytes >= next_sync) {
					if (fdatasync(fd) != 0) {
						perror("albox-flash-stream: fdatasync");
						goto done;
					}
					next_sync += 32ULL * 1024 * 1024;
				}
			}
			off += take;
		}
		total_bytes += (uint64_t)got;
		if (clock_gettime(CLOCK_MONOTONIC, &now_ts) == 0 && timespec_ge(now_ts, next_report)) {
			emit_progress(total_bytes, expected_size, &start_ts, &now_ts);
			while (timespec_ge(now_ts, next_report))
				next_report = timespec_add(next_report, interval_sec);
		}
	}
	while (index < count) {
		finish_range(&ranges[index]);
		if (ranges[index].active)
			goto done;
		index++;
	}
	if (total_bytes != expected_size) {
		fprintf(stderr, "albox-flash-stream: short stream input=%llu expected=%llu\n",
			(unsigned long long)total_bytes, (unsigned long long)expected_size);
		errno = EIO;
		goto done;
	}
	if (output_bytes != mapped_blocks * WRITER_BLOCK_SIZE) {
		fprintf(stderr, "albox-flash-stream: mapped output=%llu expected=%llu\n",
			(unsigned long long)output_bytes,
			(unsigned long long)(mapped_blocks * WRITER_BLOCK_SIZE));
		errno = EIO;
		goto done;
	}
	if (fsync(fd) != 0) {
		perror("albox-flash-stream: fsync");
		goto done;
	}
	if (close(fd) != 0) {
		perror("albox-flash-stream: close");
		fd = -1;
		goto done;
	}
	fd = -1;
	if (write_bytes_file(bytes_path, total_bytes) != 0 ||
	    write_bytes_file(mapped_path, output_bytes) != 0) {
		perror("albox-flash-stream: byte counters");
		goto done;
	}
	if (clock_gettime(CLOCK_MONOTONIC, &now_ts) != 0)
		now_ts = start_ts;
	emit_progress(total_bytes, expected_size, &start_ts, &now_ts);
	rc = 0;

done:
	saved = errno;
	if (rc != 0) {
		(void)write_bytes_file(bytes_path, total_bytes);
		(void)write_bytes_file(mapped_path, output_bytes);
	}
	if (fd >= 0)
		(void)close(fd);
	free(ranges);
	errno = saved;
	return rc;
}

int main(int argc, char **argv)
{
	uint64_t expected_size = 0;
	uint64_t want_mapped = 0;
	double interval_sec = DEFAULT_INTERVAL_SEC;

	if (argc == 2 && argv[1][0]) {
		if (parse_u64_env("ALBOX_IMAGE_SIZE", &expected_size) != 0 ||
		    parse_interval_env("ALBOX_PROGRESS_INTERVAL", DEFAULT_INTERVAL_SEC, &interval_sec) != 0) {
			fprintf(stderr, "albox-flash-stream: invalid configuration\n");
			return 2;
		}
		return legacy_stream(argv[1], expected_size, interval_sec);
	}
	if (argc == 5 && argv[1][0] && argv[2][0] && argv[3][0] && argv[4][0]) {
		if (parse_u64_env("ALBOX_IMAGE_SIZE", &expected_size) != 0 ||
		    parse_interval_env("ALBOX_PROGRESS_INTERVAL", DEFAULT_INTERVAL_SEC, &interval_sec) != 0) {
			fprintf(stderr, "albox-flash-stream: invalid configuration\n");
			return 2;
		}
		if (getenv("ALBOX_MAPPED_BLOCKS")) {
			if (parse_u64_env("ALBOX_MAPPED_BLOCKS", &want_mapped) != 0) {
				fprintf(stderr, "albox-flash-stream: invalid ALBOX_MAPPED_BLOCKS\n");
				return 2;
			}
		}
		return mapped_stream(argv[1], argv[2], argv[3], argv[4],
				     expected_size, want_mapped, interval_sec);
	}
	fprintf(stderr, "usage: %s <stream-bytes-file> [ranges target-device mapped-bytes-file]\n",
		argc > 0 ? argv[0] : "albox-flash-stream");
	return 2;
}
