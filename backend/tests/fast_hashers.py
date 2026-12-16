from django.contrib.auth.hashers import Argon2PasswordHasher


class FastArgon2PasswordHasher(Argon2PasswordHasher):
    """The real hasher with test-sized costs (the production ones use 100 MiB per hash)."""

    time_cost = 2
    memory_cost = 1024
    parallelism = 2
