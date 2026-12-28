<?php
// IP addresses and CIDR ranges from .env, separated by commas or spaces.
function address_list($text) {
    $list = preg_split('/[\s,]+/', (string) $text, -1, PREG_SPLIT_NO_EMPTY);
    foreach ($list as $entry) {
        [$ip, $bits] = explode('/', $entry, 2) + [1 => null];
        $max = filter_var($ip, FILTER_VALIDATE_IP, FILTER_FLAG_IPV6) ? 128 : 32;
        if (!filter_var($ip, FILTER_VALIDATE_IP)
                || ($bits !== null && (!ctype_digit($bits) || $bits < 1 || $bits > $max)))
            throw new InvalidArgumentException("'$entry' is not an IP address or CIDR range");
    }
    return $list;
}
