<?php
// Merges languages/custom/<lang>.json into a language pack (.phar). Run by dev/i18n.sh inside the web container.
//   php -d phar.readonly=0 i18n-merge.php <pack.phar> <translations.json>
if ($argc < 3) { fwrite(STDERR, "usage: i18n-merge.php pack.phar translations.json\n"); exit(2); }
list(, $packFile, $jsonFile) = $argv;
$add = json_decode(file_get_contents($jsonFile), true);
if (!is_array($add)) { fwrite(STDERR, "cannot read $jsonFile\n"); exit(1); }
$entry = 'LC_MESSAGES/messages.mo.php';
$phar = new Phar($packFile);
$all = include 'phar://'.$packFile.'/'.$entry;
$n = 0;
foreach ($add as $k => $v) { if (!isset($all[$k]) || $all[$k] !== $v) $n++; $all[$k] = $v; }
$phar[$entry] = '<?php return '.var_export($all, true).';';
echo "merged $n texts, pack now has ".count($all)." entries\n";
