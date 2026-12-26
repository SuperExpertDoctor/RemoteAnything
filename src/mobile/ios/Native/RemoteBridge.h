#pragma once

#ifdef __cplusplus
extern "C" {
#endif

// Synchronous. Call off the UI thread. Arguments are UTF-8, with no embedded
// NUL. A successful response starts with '+', an error with '-'. Release
// with ra_free. A null result signals allocation failure.
//
// fingerprint(host, port) -> SHA256 fingerprint
// connect(uniqueID, host, port, trustedFingerprint, user, passwordOrPassphrase, privateKey)
// All operations below take uniqueID as the first argument:
//   disconnect, boardStatus, stopBoard
//   exec(command [, stdin]), terminal(input), list(remoteFolder)
//   download(remoteFile, localFile), upload(remoteFile, localFile)
//   startBoard(command, remotePort [, localPort]) -> bound loopback port
char *ra_call(const char *operation, const char *const *arguments, int count);
void ra_free(char *value);

// Input count and return value count doubles, not points. Reserve room for
// 2 * budget doubles in result. Inputs are alternating step and value.
int ra_curve(const double *pairs, int count, int budget, double smoothing, double *result);
// Previous and next each have five counters. Result holds CPU, RX and TX.
// Pass NULL for previous when there has been no successful sample yet.
void ra_rates(const double *previous, const double *next, double *result);
int ra_idle(double load, double used, double limit, double limitMB);

#ifdef __cplusplus
}
#endif
