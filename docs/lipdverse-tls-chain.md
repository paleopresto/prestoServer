# TLS certificate verification failures for lipdverse.org

*Observed 2026-11-04.*

## What we saw

From inside the Presto containers, HTTPS requests to lipdverse.org started
failing certificate verification:

- Python (`requests`/certifi): `CERTIFICATE_VERIFY_FAILED: unable to get local
  issuer certificate`
- Node.js 20: `UNABLE_TO_GET_ISSUER_CERT_LOCALLY`

In a web browser, the same sites load without any warning.

## How we looked into it

**1. The certificates the server sends.**

```bash
openssl s_client -connect lipdverse.org:443 -servername lipdverse.org </dev/null 2>/dev/null \
  | grep -E "^ *[0-9] s:|^ +i:|Verify return"
```

The server sends two certificates:

```
0  s: CN=lipdverse.com  (SAN lipdverse.com, lipdverse.org; issued 2026-09-16)
   i: InCommon Intermediate CA - OVG2C
1  s: InCommon Intermediate CA - OVG2C
   i: emSign Root TLS CA - G1
Verify return code: 20 (unable to get local issuer certificate)
```

**2. Other hosts, for comparison.** We ran the same command against other
hosts:

| Host | IP | Certificates sent | Result |
|---|---|---|---|
| lipdverse.org / lipdverse.com | 134.114.138.41 | 2 | code 20 |
| lipd.net / www.lipd.net | 134.114.138.41 | 2 | code 20 |
| paleopresto.com | 134.114.138.41 | 2 | code 20 |
| nau.edu | 4.242.159.29 | 3 | ok |
| in.nau.edu | — | 3 | ok |
| linked.earth | — | 3 | ok |

nau.edu and in.nau.edu use the same InCommon intermediate. They also send a
third certificate:

```
2  s: emSign Root TLS CA - G1
   i: emSign Root CA - G1
```

**3. Whether our trust stores include the root.** The second certificate is
signed by emSign Root TLS CA - G1. That root is not in the certifi bundle we
use (version 2026.10.23, which is the Mozilla list). The bundle does include
**emSign Root CA - G1**.

**4. Where the third certificate comes from.** The intermediate's "CA Issuers"
link points to <http://repository.emsign.com/certs/EMIncommonOVG2C.p7c>. That
file contains a version of emSign Root TLS CA - G1 signed by emSign Root CA - G1.
This is the same certificate nau.edu sends third:

```
subject: CN=emSign Root TLS CA - G1, O=eMudhra Technologies Limited, C=IN
issuer:  CN=emSign Root CA - G1, OU=emSign PKI, O=eMudhra Technologies Limited, C=IN
valid:   2024-07-11 to 2039-07-09
SHA-256: 9B:91:34:76:EA:B4:76:E2:1E:08:87:DB:CD:E4:43:45:D1:35:9D:28:11:6B:83:B7:CD:3E:87:BD:80:7E:BF:68
```

**5. Confirming that this certificate is what's missing.**

```bash
openssl verify -CAfile certifi.pem          -untrusted inter.pem leaf.pem   # fails
openssl verify -CAfile certifi+cross.pem    -untrusted inter.pem leaf.pem   # OK
```

With that one certificate added, the lipdverse.org chain verifies against our
existing trust store.

## What seems to be missing

For clients that use the Mozilla trust list, the chain from lipdverse.org,
lipd.net and paleopresto.com seems to need the cross-signed
**emSign Root TLS CA - G1** certificate above. nau.edu includes it as the third
certificate. Browsers can fetch a missing certificate themselves, which would
explain why they show no error.

Including that certificate as the third in the chain sent by 134.114.138.41
would let these clients verify the sites without changes on their side. After
such a change, the `openssl s_client` command in step 1 should show three
certificates and `Verify return code: 0 (ok)`.

## How this affects Presto

Presto, a paleoclimate reconstruction platform, downloads LiPD data from
lipdverse.org in its server containers and in GitHub Actions workflows. Until
we added the workaround below, these all failed with the errors above:

- downloading LiPD files to check user-selected records for duplicates;
- refreshing our copy of the LiPDverse query table and compilation metadata;
- building the data for user reconstructions that run in GitHub Actions.

Presto is also due to move to paleopresto.com. That domain shows the same
result as lipdverse.org, so HTTPS calls to it from scripts and services would
likely fail the same way.

Other LiPDverse users whose tools use the Mozilla trust list may see the same
errors: for example pylipd, lipdR in CI, or scripts on Linux servers.

## Workaround on our side

We now ship the cross-signed certificate above with our containers and add it
to their trust list. This works for Presto. Other clients of these sites would
each need the same change.
