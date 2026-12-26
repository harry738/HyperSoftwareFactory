# Test certificates for the prober

For `factory/test_prober.py` (`RM-071`) and nothing else. No system trusts this CA, and nothing outside that test may.

| File | What it is |
|---|---|
| `ca.pem` | A test CA certificate, valid 2020 to 2120. Its key was deleted after it signed the leaf, so it can sign nothing more. |
| `leaf.pem` | A server certificate from that CA for `localhost` and `staging.project-alpha.example`, valid 2020 to 2120. |
| `tls.cnf` | The extensions of both, for the commands below. |

There is no private key here, so a secret scanner has nothing to find. The leaf's key is public on purpose: the test derives it from a fixed phrase (`leaf_key_pem` in `factory/test_prober.py`) and writes it to a temporary folder. The tests need no `openssl`.

To make both again, with OpenSSL 3.4 or later, in this folder:

```bash
python ../../test_prober.py --leaf-key > leaf.key
openssl ecparam -name prime256v1 -genkey -noout -out ca.key
openssl req -x509 -new -key ca.key -config tls.cnf -not_before 20200101000000Z -not_after 21200101000000Z -out ca.pem
openssl req -new -key leaf.key -config tls.cnf -subj "/CN=HSF prober test leaf" -out leaf.csr
openssl x509 -req -in leaf.csr -CA ca.pem -CAkey ca.key -extfile tls.cnf -extensions leaf \
  -not_before 20200101000000Z -not_after 21200101000000Z -out leaf.pem
rm ca.key leaf.key leaf.csr
```
