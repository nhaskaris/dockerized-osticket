<?php
// Prints the list in the named environment variable the way Apache reads it; fails when it is empty or wrong.
require __DIR__ . '/addresses.php';
try {
    $list = address_list(getenv($argv[1])) ?: throw new InvalidArgumentException('no address in it');
} catch (InvalidArgumentException $e) {
    fwrite(STDERR, preg_replace('/^OST_/', '', $argv[1]) . ' is wrong: ' . $e->getMessage() . "\n");
    exit(1);
}
echo implode(' ', $list);
