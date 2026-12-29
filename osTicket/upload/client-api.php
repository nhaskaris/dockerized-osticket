<?php
/*********************************************************************
    client-api.php

    JSON API of the React support portal (the pages people use to open
    and follow tickets). It does what the classic pages did, with the
    same osTicket classes, and answers in JSON.

    Reading routes use GET, the rest POST with the X-CSRFToken header
    (checked by client.inc.php). The portal is open to guests, so a
    route that needs a signed-in user says so with 401.

    The routes are split over files by subject: this one holds the
    shared helpers and the public pages; include/client/api/ holds the
    knowledge base, tickets, sign-in and account, and status page.
**********************************************************************/
require('client.inc.php');
require_once(INCLUDE_DIR.'class.dynamic_forms.php');
require_once(INCLUDE_DIR.'class.faq.php');
require_once(INCLUDE_DIR.'class.page.php');
require_once(INCLUDE_DIR.'class.issue.php');

function cl_json($data, $code = 200) {
    header('Content-Type: application/json; charset=utf-8');
    header('Cache-Control: no-store');
    http_response_code($code);
    echo json_encode($data, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES | JSON_PARTIAL_OUTPUT_ON_ERROR);
    exit;
}

function cl_fail($message, $code = 422, $extra = array()) {
    cl_json(array('error' => $code == 401 ? 'auth' : ($code == 404 ? 'notfound' : 'invalid'), 'message' => $message) + $extra, $code);
}

function cl_post() {
    if ($_SERVER['REQUEST_METHOD'] !== 'POST')
        cl_json(array('error' => 'method', 'message' => 'POST required'), 405);
}

// the request body: JSON, or a form post (the file uploads come as multipart with a "data" JSON part)
function cl_body() {
    static $in = null;
    if ($in !== null) return $in;
    if (isset($_POST['data']) && is_string($_POST['data']))
        $d = json_decode($_POST['data'], true);
    elseif (stripos(isset($_SERVER['CONTENT_TYPE']) ? $_SERVER['CONTENT_TYPE'] : '', 'json') !== false)
        $d = json_decode(file_get_contents('php://input'), true);
    else
        $d = $_POST;
    return $in = (is_array($d) ? $d : array());
}

function cl_s($in, $k) {
    return isset($in[$k]) && is_scalar($in[$k]) ? trim((string) $in[$k]) : '';
}

// the signed-in user, or 401
function cl_user() {
    global $thisclient;
    if (!$thisclient || !$thisclient->getId() || !$thisclient->isValid())
        cl_fail(__('Authentication Required'), 401);
    return $thisclient;
}

function cl_text($html) {
    return trim(html_entity_decode(strip_tags((string) $html), ENT_QUOTES, 'UTF-8'));
}

// where to go after signing in: the page asked for before, else the tickets; only places on this site
function cl_dest() {
    $dest = isset($_SESSION['_client']['auth']['dest']) ? (string) $_SESSION['_client']['auth']['dest'] : '';
    if ($dest === '' || strstr($dest, 'login.php') || strstr($dest, 'client-api.php') || strstr($dest, 'ajax.php')
            || preg_match('~^[a-z][a-z0-9+.-]*:|^//~i', $dest))
        return ROOT_PATH.'tickets.php';
    $dest = ltrim($dest, '/');
    $root = ltrim(ROOT_PATH, '/');
    return '/'.(($root !== '' && strpos($dest, $root) === 0) ? $dest : $root.$dest);
}

// the files a person attaches, as the Settings > Tickets limits allow
function cl_uploads(&$errors) {
    global $cfg;
    $files = array();
    if (empty($_FILES['files']) || !is_array($_FILES['files']['name']))
        return $files;
    $allowed = array_filter(array_map('trim', preg_split('/[\s,]+/', strtolower($cfg->getAllowedFileTypes()))));
    $any = !$allowed || in_array('.*', $allowed) || in_array('*', $allowed);
    $max = (int) $cfg->getMaxFileSize();
    foreach ($_FILES['files']['name'] as $i => $name) {
        $err = $_FILES['files']['error'][$i];
        if ($err == UPLOAD_ERR_NO_FILE) continue;
        $name = Format::sanitize($name);
        $tmp = $_FILES['files']['tmp_name'][$i];
        if ($err || !is_uploaded_file($tmp)) {
            $errors['files'] = sprintf(__('%s: unable to upload'), $name);
            continue;
        }
        $ext = '.'.strtolower(pathinfo($name, PATHINFO_EXTENSION));
        if (!$any && !in_array($ext, $allowed)) {
            $errors['files'] = sprintf(__('%s: file type is not allowed'), $name);
            continue;
        }
        if ($max && $_FILES['files']['size'][$i] > $max) {
            $errors['files'] = sprintf(__('%s is too big'), $name).' ('.Format::file_size($max).')';
            continue;
        }
        $files[] = array('name' => $name, 'type' => $_FILES['files']['type'][$i], 'data' => file_get_contents($tmp), 'size' => (int) $_FILES['files']['size'][$i]);
    }
    return $files;
}

function cl_avatar($who, $size = 48) {
    global $cfg;
    if (!$who || !$cfg->isAvatarsEnabled())
        return null;
    try {
        $a = $who->getAvatar($size);
        return $a ? (string) $a->getUrl($size) : null;
    } catch (Throwable $e) {
        return null;
    }
}

function cl_has_kb() {
    global $cfg;
    return $cfg->isKnowledgebaseEnabled() && FAQ::countPublishedFAQs();
}

function cl_may_open() {
    global $cfg;
    // as the classic menu: not possible only when nobody can register and signing in is required
    return $cfg->getClientRegistrationMode() != 'disabled' || !$cfg->isClientLoginRequired();
}

// ---- form fields: what the portal draws for a ticket, user or profile form
function cl_kind($f) {
    if ($f instanceof BooleanField) return 'bool';
    if ($f instanceof ThreadEntryField) return 'message';
    if ($f instanceof FileUploadField) return 'file';
    // the Turnstile plugin's field: the page draws Cloudflare's widget
    if ($f instanceof TurnstileField) return 'turnstile';
    if ($f instanceof TextareaField) return 'memo';
    if ($f instanceof DatetimeField) return 'date';
    if ($f instanceof ChoiceField) return 'choice';
    return 'text';
}

function cl_field($f, $value = null, $error = '') {
    $kind = cl_kind($f);
    $choices = array();
    $multi = false;
    $time = false;
    if ($kind === 'choice') {
        foreach ((array) $f->getChoices() as $k => $v)
            $choices[] = array('key' => (string) $k, 'name' => (string) $v);
        $conf = $f->getConfiguration();
        $multi = !empty($conf['multiselect']);
    }
    if ($kind === 'date') {
        $conf = $f->getConfiguration();
        $time = !empty($conf['time']);
    }
    if ($value === null) {
        $d = $f->get('default');
        $value = is_scalar($d) && $d !== false ? $d : '';
    }
    if ($kind === 'bool')
        $value = (bool) $value;
    elseif ($kind === 'choice' && $multi && !is_array($value))
        $value = $value === '' ? array() : array((string) $value);
    elseif (is_array($value) || is_object($value))
        $value = '';
    return array(
        'id' => (string) $f->get('id'),
        'name' => (string) $f->get('name'),
        'label' => (string) $f->getLocal('label'),
        'hint' => (string) $f->getLocal('hint'),
        'kind' => $kind,
        'required' => (bool) $f->isRequiredForUsers(),
        'choices' => $choices,
        'multi' => $multi,
        'time' => $time,
        'value' => $value,
        'error' => $error,
    ) + ($kind === 'turnstile' ? array('sitekey' => (string) TurnstileField::$cf_site_key) : array());
}

// the fields of a list of forms a person fills in; the ticket form's built-in fields are drawn by the page itself
function cl_form_groups($forms, $skip = array()) {
    $groups = array();
    foreach ($forms as $df) {
        if (!$df || (method_exists($df, 'isDeleted') && $df->isDeleted()))
            continue;
        $fields = array();
        foreach ($df->getFields() as $f) {
            if (!$f->isEnabled() || !$f->isVisibleToUsers())
                continue;
            if (in_array($f->get('name'), $skip, true) && $df->get('type') == 'T')
                continue;
            $fields[] = cl_field($f);
        }
        if ($fields)
            $groups[] = array('title' => (string) $df->getTitle(), 'fields' => $fields);
    }
    return $groups;
}

// values posted for fields: {fieldId: value}; the form widgets look values up by id or name
function cl_field_vars($in, array $names) {
    $vars = array();
    foreach ((array) (isset($in['fields']) ? $in['fields'] : array()) as $key => $val) {
        $key = (string) $key;
        if (ctype_digit($key)) {
            $df = DynamicFormField::lookup((int) $key);
            $impl = $df ? $df->getImpl() : null;
            if ($impl && cl_kind($impl) === 'bool')
                $val = $val ? array((int) $key) : array();
            $vars[$key] = $val;
        }
        elseif (in_array($key, $names, true) && is_scalar($val))
            $vars[$key] = (string) $val;
    }
    return $vars;
}

TextDomain::configureForUser($thisclient);
// values a bot check adds to a form (the plugins read them from $_POST) travel in the JSON body
if ($_SERVER['REQUEST_METHOD'] === 'POST')
    foreach (cl_body() as $k => $v)
        if (is_string($v) && !isset($_POST[$k])) $_POST[$k] = $v;
$route = isset($_GET['r']) ? (string) $_GET['r'] : '';

if (defined('CLIENT_OFFLINE') && $route !== 'strings' && $route !== 'session')
    cl_json(array('error' => 'offline', 'message' => __('Offline')), 503);

if ($route === 'strings') {
    // scp/app/strings.json is written at build time: every text the React code passes to t()
    $keys = json_decode((string) @file_get_contents(__DIR__.'/scp/app/strings.json'), true);
    $out = array();
    foreach ((is_array($keys) ? $keys : array()) as $k)
        $out[$k] = __($k);
    cl_json(array('strings' => (object) $out));
}

// what every page needs: the user, the menu, the look
if ($route === 'session') {
    $user = null;
    if ($thisclient && $thisclient->getId() && $thisclient->isValid()) {
        $acct = $thisclient->getAccount();
        $user = array(
            'name' => (string) $thisclient->getName(),
            'email' => (string) $thisclient->getEmail(),
            'guest' => (bool) $thisclient->isGuest(),
            'ticketId' => $thisclient->isGuest() ? (int) $thisclient->getTicketId() : 0,
            'tickets' => $thisclient->isGuest() ? 0 : (int) $thisclient->getNumTickets($thisclient->canSeeOrgTickets()),
            'mustChangePassword' => (bool) ($acct && $acct->isPasswdResetForced()),
            'logout' => ROOT_PATH.'logout.php?auth='.$ost->getLinkToken(),
        );
    }
    $langs = array();
    $current = Internationalization::getCurrentLanguage();
    foreach ((array) Internationalization::getConfiguredSystemLanguages() as $code => $info)
        $langs[] = array('code' => (string) $code, 'name' => (string) Internationalization::getLanguageDescription($code),
            'flag' => (string) @$info['flag']);
    $info = $current ? Internationalization::getLanguageInfo($current) : null;
    cl_json(array(
        'offline' => defined('CLIENT_OFFLINE'),
        'title' => (string) ($cfg->getTitle() ?: __('Support Ticket System')),
        'company' => (string) ($ost->company ?: 'osTicket.com'),
        'logo' => ROOT_PATH.'logo.php',
        'headerColor' => (string) $ost->getConfig()->get('header_color', '#004976'),
        'footerColor' => (string) $ost->getConfig()->get('footer_color', '#004976'),
        'csrf' => $ost->getCSRFToken(),
        'user' => $user,
        'lang' => (string) $current,
        'rtl' => (bool) ($info && isset($info['direction']) && $info['direction'] == 'rtl'),
        'langs' => count($langs) > 1 ? $langs : array(),
        'nav' => array(
            'kb' => (bool) cl_has_kb(),
            'status' => (bool) Issue::isPublic(),
            'open' => (bool) cl_may_open(),
        ),
        'registration' => (string) $cfg->getClientRegistrationMode(),
        'registrationOpen' => (bool) $cfg->isClientRegistrationEnabled(),
        'loginRequired' => (bool) $cfg->isClientLoginRequired(),
        'allowReset' => (bool) $cfg->allowPasswordReset(),
        'verifyEmail' => (bool) $cfg->isClientEmailVerificationRequired(),
        'poweredBy' => 'https://osticket.com',
    ));
}

// ---- home page and the other pages of the site
function cl_sidebar() {
    global $cfg;
    $faqs = array();
    if ($cfg->isKnowledgebaseEnabled()) {
        $q = FAQ::getFeatured()->select_related('category')->limit(5);
        foreach ($q->all() as $F)
            $faqs[] = array('id' => (int) $F->getId(), 'question' => (string) $F->getLocalQuestion());
    }
    $pages = array();
    foreach (Page::getActivePages()->filter(array('type' => 'other')) as $P)
        $pages[] = array('slug' => (string) $P->getNameAsSlug(), 'name' => (string) $P->getLocalName());
    return array('faqs' => $faqs, 'pages' => $pages);
}

if ($route === 'home') {
    $page = $cfg->getLandingPage();
    $featured = array();
    if ($cfg->isKnowledgebaseEnabled()) {
        foreach (Category::getFeatured() as $C) {
            $arts = array();
            foreach ($C->getTopArticles() as $F)
                $arts[] = array('id' => (int) $F->getId(), 'question' => (string) $F->getQuestion(), 'teaser' => cl_text($F->getTeaser()));
            $featured[] = array('name' => (string) $C->getName(), 'articles' => $arts);
        }
    }
    cl_json(array(
        'image' => (string) $cfg->get('landing_image_url'),
        'html' => $page ? (string) $page->getBodyWithImages() : '',
        'featured' => $featured,
        'sidebar' => cl_sidebar(),
    ));
}

if ($route === 'page') {
    // a page of the site (Admin Panel > Manage > Pages, type "other"), found by its address
    $slug = Format::slugify(isset($_GET['slug']) ? (string) $_GET['slug'] : '');
    $first = explode('-', $slug);
    $found = null;
    foreach (Page::objects()->filter(array('name__like' => $first[0].'%')) as $P)
        if (Format::slugify($P->name) == $slug) { $found = $P; break; }
    if (!$found || !$found->isActive() || $found->getType() != 'other')
        cl_fail(__('Page Not Found'), 404);
    cl_json(array('name' => (string) $found->getLocalName(), 'html' => (string) $found->getLocalBodyWithImages(), 'sidebar' => cl_sidebar()));
}

require CLIENTINC_DIR.'api/kb.php';
require CLIENTINC_DIR.'api/tickets.php';
require CLIENTINC_DIR.'api/account.php';
require CLIENTINC_DIR.'api/status.php';

cl_json(array('error' => 'route', 'message' => 'Unknown route'), 404);
