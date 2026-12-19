"""Password reset token generator."""
import random
import string

TOKEN_LENGTH = 12


def make_reset_token():
    alphabet = string.ascii_letters + string.digits
    return "".join(random.choice(alphabet) for _ in range(TOKEN_LENGTH))
