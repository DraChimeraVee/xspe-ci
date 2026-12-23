/* csrun.c - two DXBC compute shaders on Direct3D 11's software device (WARP), the same inputs, their buffers compared. csrun OLD NEW
 * SPDX-License-Identifier: GPL-3.0-or-later
 * Each reads and writes u0, a structured buffer of words, in one group of one thread. The runtime checks a container when it makes the
 * shader; a refusal is said. */
#define COBJMACROS
#include <windows.h>
#include <d3d11.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define WORDS 64
static unsigned long long seed = 20261223;
static unsigned rnd(void) { seed = seed * 6364136223846793005ull + 1442695040888963407ull; return (unsigned) (seed >> 32); }
static unsigned word(void)
{
	static const unsigned odd[] = {0, 1, 2, 31, 32, 0x7fffffff, 0x80000000u, 0xffffffffu, 0x3f800000, 0xbf800000u, 0x7f800000, 0xff800000u,
		0x7fc00000, 0x7f800001, 0x00000001, 0x007fffff, 0x00800000, 0x7f7fffff, 0x4b800000, 0x34000000};
	unsigned k = rnd() % 8;
	union { float f; unsigned u; } v;
	if (k == 0) return odd[rnd() % (sizeof(odd) / sizeof(*odd))];
	if (k == 1) return rnd() % 64;
	if (k < 5) { v.f = ((int) rnd() % 100000) / 128.0f; return v.u; }
	return rnd();
}

int main(int argc, char **argv)
{
	ID3D11Device *d; ID3D11DeviceContext *x; ID3D11ComputeShader *cs[2]; ID3D11Buffer *b, *back; ID3D11UnorderedAccessView *u;
	D3D_FEATURE_LEVEL want = D3D_FEATURE_LEVEL_11_0, have; HRESULT hr; int i, runs = 20000, differ = 0, wrote = 0;
	if (argc < 3) return 2;
	hr = D3D11CreateDevice(NULL, D3D_DRIVER_TYPE_WARP, NULL, 0, &want, 1, D3D11_SDK_VERSION, &d, &have, &x);
	if (FAILED(hr)) { printf("no WARP device: %08lx\n", (unsigned long) hr); return 2; }
	for (i = 0; i < 2; i++) {
		static char buf[1 << 20]; FILE *f = fopen(argv[1 + i], "rb"); size_t n;
		if (!f) { perror(argv[1 + i]); return 2; }
		n = fread(buf, 1, sizeof(buf), f); fclose(f);
		hr = ID3D11Device_CreateComputeShader(d, buf, n, NULL, &cs[i]);
		printf("CreateComputeShader(%s, %u bytes): %08lx\n", argv[1 + i], (unsigned) n, (unsigned long) hr);
		if (FAILED(hr)) return 1;
	}
	{
		D3D11_BUFFER_DESC a = {WORDS * 4, D3D11_USAGE_DEFAULT, D3D11_BIND_UNORDERED_ACCESS, 0, D3D11_RESOURCE_MISC_BUFFER_STRUCTURED, 4};
		D3D11_BUFFER_DESC r = {WORDS * 4, D3D11_USAGE_STAGING, 0, D3D11_CPU_ACCESS_READ, 0, 0};
		if (FAILED(ID3D11Device_CreateBuffer(d, &a, NULL, &b)) || FAILED(ID3D11Device_CreateBuffer(d, &r, NULL, &back))
			|| FAILED(ID3D11Device_CreateUnorderedAccessView(d, (ID3D11Resource *) b, NULL, &u))) { puts("no buffer"); return 2; }
	}
	ID3D11DeviceContext_CSSetUnorderedAccessViews(x, 0, 1, &u, NULL);
	for (i = 0; i < runs; i++) {
		unsigned in[WORDS], out[2][WORDS]; int k;
		for (k = 0; k < WORDS; k++) in[k] = word();
		for (k = 0; k < 2; k++) {
			D3D11_MAPPED_SUBRESOURCE m;
			ID3D11DeviceContext_UpdateSubresource(x, (ID3D11Resource *) b, 0, NULL, in, 0, 0);
			ID3D11DeviceContext_CSSetShader(x, cs[k], NULL, 0);
			ID3D11DeviceContext_Dispatch(x, 1, 1, 1);
			ID3D11DeviceContext_CopyResource(x, (ID3D11Resource *) back, (ID3D11Resource *) b);
			if (FAILED(ID3D11DeviceContext_Map(x, (ID3D11Resource *) back, 0, D3D11_MAP_READ, 0, &m))) { puts("no map"); return 2; }
			memcpy(out[k], m.pData, sizeof(in));
			ID3D11DeviceContext_Unmap(x, (ID3D11Resource *) back, 0);
		}
		wrote += memcmp(in, out[0], sizeof(in)) != 0;
		if (memcmp(out[0], out[1], sizeof(in))) {
			if (differ++ < 4)
				for (k = 0; k < WORDS; k++)
					if (out[0][k] != out[1][k]) printf("run %d, word %d: %08x and %08x; words 0 to 7 in: %08x %08x %08x %08x %08x %08x %08x %08x\n", i, k, out[0][k], out[1][k],
						in[0], in[1], in[2], in[3], in[4], in[5], in[6], in[7]);
		}
	}
	printf("%d runs, %d of them wrote, %d differ\n", runs, wrote, differ);
	return differ || !wrote;
}
