"""登录密码加密单测（由开发期探针脚本移植）。"""
import base64
import unittest

import libic
from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

SALT = "Ab3dEf6hJk8mNp2q"
PWD = "Passw0rd!@#"


class CryptoTest(unittest.TestCase):
    def test_encrypt_password_roundtrip(self):
        ct = libic.encrypt_password(PWD, SALT)
        data = base64.b64decode(ct)
        dec = Cipher(algorithms.AES(SALT.encode()), modes.CBC(SALT.encode())).decryptor()
        padded = dec.update(data) + dec.finalize()
        unpad = padding.PKCS7(128).unpadder()
        plain = unpad.update(padded) + unpad.finalize()
        self.assertEqual(plain[64:64 + len(PWD)].decode(), PWD)

    def test_random_iv_changes_ciphertext(self):
        a = libic.encrypt_password(PWD, SALT)
        b = libic.encrypt_password(PWD, SALT)
        self.assertNotEqual(a, b)

    def test_bad_salt_length_raises(self):
        with self.assertRaises(libic.LibError):
            libic.encrypt_password(PWD, "short")


if __name__ == "__main__":
    unittest.main()
