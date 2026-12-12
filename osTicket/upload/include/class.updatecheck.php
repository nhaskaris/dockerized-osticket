<?php
/*
    class.updatecheck.php

    Looks for a newer release of this osTicket build on GitHub and remembers the answer.
    Notify only: it never downloads or changes any file.
*/
class UpdateCheck {
    const REPO = 'nhaskaris/dockerized-osticket';
    const TTL = 43200; // re-check at most every 12 hours

    /** Version of this build (include/fork-version.txt), e.g. 2.0.0 */
    static function version() {
        $f = dirname(__FILE__).'/fork-version.txt';
        $v = is_readable($f) ? trim((string) file_get_contents($f)) : '';
        return $v !== '' ? $v : '0.0.0';
    }

    static function enabled() {
        global $ost;
        return !$ost || $ost->getConfig()->get('update_check') !== 'no'; // on unless switched off
    }

    static function setEnabled($on) {
        global $ost;
        return $ost->getConfig()->update('update_check', $on ? 'yes' : 'no');
    }

    /** GitHub's "latest release" feed; admins can point update_feed elsewhere (used by the local test kit) */
    static function feedUrl() {
        global $ost;
        $u = $ost ? trim((string) $ost->getConfig()->get('update_feed')) : '';
        return $u !== '' ? $u : 'https://api.github.com/repos/'.self::REPO.'/releases/latest';
    }

    /** Last stored answer: tag, name, url, notes, published, checked (unix time), error */
    static function cached() {
        global $ost;
        $j = $ost ? json_decode((string) $ost->getConfig()->get('update_latest'), true) : null;
        return is_array($j) ? $j : array();
    }

    static function norm($tag) { return ltrim(trim((string) $tag), 'vV'); }

    /** The newer release to offer, or null */
    static function available() {
        $c = self::cached();
        if (empty($c['tag']) || !self::enabled()) return null;
        return version_compare(self::norm($c['tag']), self::norm(self::version()), '>') ? $c : null;
    }

    /** Ask the feed (unless the stored answer is fresh and $force is false) and store the result */
    static function check($force=false) {
        global $ost;
        $c = self::cached();
        if (!$force && !empty($c['checked']) && time() - $c['checked'] < self::TTL)
            return $c;
        list($rel, $err) = self::fetch(self::feedUrl());
        if ($rel) {
            $c = array('tag' => (string) ($rel['tag_name'] ?? ''), 'name' => (string) ($rel['name'] ?? ''),
                'url' => (string) ($rel['html_url'] ?? ''), 'notes' => (string) ($rel['body'] ?? ''),
                'published' => (string) ($rel['published_at'] ?? ''), 'checked' => time(), 'error' => '');
        } else {
            $c['checked'] = time();   // back off for a while even when it failed
            $c['error'] = $err;
        }
        $ost->getConfig()->update('update_latest', json_encode($c));
        return $c;
    }

    /** @return array(release|null, error message) */
    static function fetch($url) {
        if (!function_exists('curl_init'))
            return array(null, 'PHP curl is not available');
        $ch = curl_init($url);
        curl_setopt_array($ch, array(
            CURLOPT_RETURNTRANSFER => true, CURLOPT_FOLLOWLOCATION => true, CURLOPT_MAXREDIRS => 3,
            CURLOPT_CONNECTTIMEOUT => 4, CURLOPT_TIMEOUT => 8, CURLOPT_SSL_VERIFYPEER => true,
            CURLOPT_PROTOCOLS => CURLPROTO_HTTP | CURLPROTO_HTTPS, CURLOPT_REDIR_PROTOCOLS => CURLPROTO_HTTP | CURLPROTO_HTTPS,
            CURLOPT_USERAGENT => 'osticket-update-check', CURLOPT_HTTPHEADER => array('Accept: application/vnd.github+json'),
        ));
        $body = curl_exec($ch);
        $code = (int) curl_getinfo($ch, CURLINFO_HTTP_CODE);
        $err = curl_error($ch);
        curl_close($ch);
        if ($body === false || !$code) return array(null, $err ?: 'No response');
        if ($code == 404) return array(null, 'No release has been published yet');
        if ($code != 200) return array(null, 'GitHub answered HTTP '.$code);
        $j = json_decode($body, true);
        if (!is_array($j) || empty($j['tag_name'])) return array(null, 'Unexpected answer');
        return array($j, '');
    }

    /** Error stored with the check (in English, so it reads right in any agent's language) */
    static function errorText($e) {
        if (preg_match('/^GitHub answered HTTP (\d+)$/', (string) $e, $m))
            return sprintf(__('GitHub answered HTTP %d'), (int) $m[1]);
        return __((string) $e);
    }

    static function onCron($o=null, &$data=null) {
        if (self::enabled())
            self::check(false);
    }
}

Signal::connect('cron', array('UpdateCheck', 'onCron'));
