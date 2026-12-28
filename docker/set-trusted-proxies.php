<?php
// Docker only: writes TRUSTED_PROXIES from .env into ost-config.php. Nothing else in the file changes.
require __DIR__ . '/addresses.php';

function stop($why) {
    fwrite(STDERR, "TRUSTED_PROXIES not applied: $why\n");
    exit(0);
}

try {
    $list = address_list(getenv('OST_TRUSTED_PROXIES'));
} catch (InvalidArgumentException $e) {
    stop($e->getMessage());
}
if (!$list)
    exit(0);

$file = realpath($argv[1]) ?: stop('there is no ost-config.php');
$old = file_get_contents($file);
$line = "define('TRUSTED_PROXIES', '" . implode(',', $list) . "');";
$define = '/^[ \t]*define\(\s*([\'"])TRUSTED_PROXIES\1\s*,\s*([\'"])[^\'"\n]*\2\s*\)\s*;/m';
if (preg_match($define, $old))
    $new = preg_replace($define, $line, $old, 1);
elseif (preg_match('/^[^#\/\n]*define\(\s*[\'"]TRUSTED_PROXIES/m', $old))
    stop('ost-config.php defines it in a form this script does not change');
else
    $new = preg_replace('/^(?=[ \t]*define\(\s*[\'"]OSTINSTALLED)/m', "$line\n", $old, 1);
if ($new === $old)
    exit(0);
if (strpos($new, $line) === false)
    stop('could not find where to add it in ost-config.php');

$tmp = "$file.new";
if (file_put_contents($tmp, $new) !== strlen($new))
    stop('could not write the new config');
chmod($tmp, fileperms($file) & 0777);
chown($tmp, fileowner($file));
chgrp($tmp, filegroup($file));
rename($tmp, $file);
echo "TRUSTED_PROXIES set to " . implode(',', $list) . "\n";
