<?php
/*********************************************************************
    app-system.php

    The admin dashboard's JSON endpoints: system logs and the information page.
    Included by app-admin.php (administrators only; it uses that file's helpers).

        GET  r=adminlogs[&type=&startDate=&endDate=&sort=&order=&p=]   list
        GET  r=adminlog&id=N                                           one entry
        POST r=adminlogmass {action: delete, ids[]}
        GET  r=adminsystem                                             information
        POST r=adminsystemcheck                                        check for a new release
**********************************************************************/
if (!defined('OSTSCPINC') || !isset($thisstaff))
    die('Access Denied');


if ($route === 'adminlogs') {
    $types = array('Error' => __('ERROR'), 'Warning' => __('WARN'), 'Debug' => __('DEBUG'));
    $type = isset($_GET['type']) && isset($types[$_GET['type']]) ? $_GET['type'] : '';
    $where = ' WHERE 1' . ($type ? ' AND log_type=' . db_input($type) : '');
    $notes = array();
    $day = function ($k) { return isset($_GET[$k]) && strlen($_GET[$k]) >= 8 ? strtotime($_GET[$k]) : 0; };
    $from = $day('startDate'); $to = $day('endDate');
    if ($to) $to += 86399;   // the whole of the last day
    if (($from && $from > time()) || ($from > $to && $to > 0)) {
        $notes['warn'] = __('Entered date span is invalid. Selection ignored.');
        $from = $to = 0;
    } else {
        if ($from) $where .= ' AND created>=FROM_UNIXTIME(' . $from . ')';
        if ($to) $where .= ' AND created<=FROM_UNIXTIME(' . $to . ')';
    }
    $sorts = array('title' => 'log.title', 'type' => 'log.log_type', 'date' => 'log.created', 'ip' => 'log.ip_address');
    list($sort, $dir) = ad_order($sorts, 'date');
    if (!isset($_GET['sort'])) $dir = isset($_GET['order']) && strtoupper($_GET['order']) === 'ASC' ? 'ASC' : 'DESC';
    $total = db_count('SELECT count(*) FROM ' . SYSLOG_TABLE . ' log' . $where);
    list($page, $per, $pages, $start) = ad_page($total);
    $res = db_query('SELECT log.* FROM ' . SYSLOG_TABLE . ' log' . $where . ' ORDER BY ' . $sorts[$sort] . ' ' . $dir . ' LIMIT ' . $start . ',' . $per);
    $rows = array();
    while ($res && ($r = db_fetch_array($res)))
        $rows[] = array('id' => (int) $r['log_id'], 'title' => (string) $r['title'], 'type' => (string) $r['log_type'], 'date' => (string) Format::daydatetime($r['created']), 'ip' => (string) $r['ip_address']);
    app_json(array('rows' => $rows, 'total' => (int) $total, 'page' => $page, 'pages' => $pages, 'sort' => $sort, 'order' => $dir,
        'types' => array_map(function ($k, $v) { return array('id' => $k, 'name' => $v); }, array_keys($types), $types), 'csrf' => $ost->getCSRFToken()) + $notes);
}
if ($route === 'adminlog') {
    $l = Log::lookup(isset($_GET['id']) ? (int) $_GET['id'] : 0);
    if (!$l) app_json(array('error' => 'missing', 'message' => sprintf(__('%s: Unknown or invalid ID.'), __('log entry'))), 404);
    app_json(array('id' => (int) $l->getId(), 'title' => (string) $l->getTitle(), 'text' => (string) str_replace(',', ', ', $l->getText()), 'type' => (string) $l->getType(),
        'date' => (string) Format::daydatetime($l->getCreateDate()), 'ip' => (string) $l->getIP()));
}
if ($route === 'adminlogmass') {
    ad_post();
    $in = app_body();
    if (strtolower(ad_str($in, 'action')) !== 'delete') app_json(array('error' => 'invalid', 'message' => __('Unknown action')), 422);
    $ids = ad_ids($in);
    db_query('DELETE FROM ' . SYSLOG_TABLE . ' WHERE log_id IN (' . implode(',', db_input($ids)) . ')');
    app_json(ad_msg(count($ids), (int) db_affected_rows(), _N('selected log entry', 'selected log entries', count($ids)), 'deleted'));
}
if ($route === 'adminsystem' || $route === 'adminsystemcheck') {
    require_once(INCLUDE_DIR.'class.updatecheck.php');
    if ($route === 'adminsystemcheck') { ad_post(); UpdateCheck::check(true); }
    $commit = GIT_VERSION != '$git' ? GIT_VERSION : ((function_exists('shell_exec') ? @shell_exec('git rev-parse HEAD | cut -b 1-8') : '') ?: '?');
    $lv = $ost->getLatestVersion('core', MAJOR_VERSION);
    $tv = THIS_VERSION;
    $gv = (GIT_VERSION == '$git') ? substr((string) (function_exists('shell_exec') ? @shell_exec('git rev-parse HEAD') : ''), 0, 7) : GIT_VERSION;
    $upToDate = $lv && ($tv[0] == 'v' ? version_compare($tv, $lv, '>=') : $lv == $gv);
    $ext = array('gd' => array('gdlib', __('Used for image manipulation and PDF printing')), 'iconv' => array('iconv', __('Useful for email processing')), 'imap' => array('imap', __('Useful for email processing')),
        'ctype' => array('ctype', __('Required for email fetching')), 'xml' => array('xml', __('XML API')), 'dom' => array('xml-dom', __('Used for HTML email processing')),
        'json' => array('json', __('Improves performance creating and processing JSON')), 'mbstring' => array('mbstring', __('Highly recommended for non western european language content')),
        'phar' => array('phar', __('Highly recommended for plugins and language packs')), 'intl' => array('intl', __('Highly recommended for non western european language content')),
        'fileinfo' => array('fileinfo', __('Used to detect file types for uploads')), 'zip' => array('zip', __('Used for ticket and task exporting')),
        'apcu' => array('APCu', __('Improves overall performance')), 'Zend Opcache' => array('Zend Opcache', __('Improves overall performance')));
    $extensions = array();
    foreach ($ext as $k => $i) $extensions[] = array('name' => $i[0], 'desc' => $i[1], 'ok' => extension_loaded($k));
    $mb = function ($sql) { return sprintf('%.2f MiB', (float) db_result(db_query($sql))); };
    $dbtz = db_timezone();
    $uc = UpdateCheck::cached();
    $langs = array();
    foreach (Internationalization::availableLanguages() as $info) {
        $p = $info['path']; if ($info['phar']) $p = 'phar://' . $p;
        $m = file_exists($p . '/MANIFEST.php') ? (include $p . '/MANIFEST.php') : null;
        $langs[] = array('code' => (string) $info['code'], 'name' => (string) Internationalization::getLanguageDescription($info['code']), 'language' => $m ? (string) $m['Language'] : '', 'path' => (string) str_replace(ROOT_DIR, '', $info['path']),
            'version' => $m ? (string) $m['Version'] : '', 'forVersion' => $m ? 'v' . ($m['Phrases-Version'] ?: '1.9') : '', 'built' => $m ? (string) $m['Build-Date'] : '');
    }
    app_json(array('csrf' => $ost->getCSRFToken(),
        'server' => array(array(__('osTicket Version'), sprintf('%s (%s)', THIS_VERSION, trim($commit))), array(__('Web Server Software'), (string) $_SERVER['SERVER_SOFTWARE']), array(__('MySQL Version'), (string) db_version()), array(__('PHP Version'), phpversion())),
        'osticketLatest' => $lv ? (string) $lv : '', 'osticketUpToDate' => $upToDate, 'upgrade' => 'https://osticket.com/download?cv=' . rawurlencode($tv[0] == 'v' ? $tv : $gv),
        'helpdesk' => array('version' => (string) UpdateCheck::version(), 'latest' => !empty($uc['tag']) ? (string) $uc['tag'] : '', 'available' => (bool) UpdateCheck::available(), 'checked' => !empty($uc['checked']) ? (string) Format::datetime($uc['checked']) : '',
            'error' => !empty($uc['error']) ? (string) UpdateCheck::errorText($uc['error']) : ''),
        'extensions' => $extensions,
        'settings' => array(array('cgi.fix_pathinfo', ini_get('cgi.fix_pathinfo') == 1, __('"1" is recommended if AJAX is not working')), array('date.timezone', (bool) ini_get('date.timezone'), ini_get('date.timezone') ?: __('Setting default timezone is highly recommended'))),
        'database' => array(array(__('Schema'), sprintf('%s (%s)', DBNAME, DBHOST)), array(__('Schema Signature'), (string) $cfg->getSchemaSignature()),
            array(__('Space Used'), $mb('SELECT sum( data_length + index_length ) / 1048576 FROM information_schema.TABLES WHERE table_schema = ' . db_input(DBNAME))),
            array(__('Space for Attachments'), $mb('SELECT (DATA_LENGTH + INDEX_LENGTH) / 1024 / 1024 FROM information_schema.TABLES WHERE TABLE_SCHEMA = ' . db_input(DBNAME) . ' AND TABLE_NAME = ' . db_input(FILE_CHUNK_TABLE))),
            array(__('Timezone'), $dbtz . ($cfg->getDbTimezone() != $dbtz ? ' (' . sprintf(__('Interpreted as %s'), $cfg->getDbTimezone()) . ')' : ''))),
        'languages' => $langs, 'audit' => (bool) PluginManager::auditPlugin()));
}

