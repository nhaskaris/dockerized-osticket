<?php
/*********************************************************************
    include/client/shell.inc.php

    The support portal is a React page (scp/app/client.html). Each
    address people already know (index.php, open.php, tickets.php ...)
    still exists, does what must happen before anything is drawn (signing
    in with a link, a download, single sign-on) and then calls
    client_app_shell(), which sends the same page for every address; the
    portal reads the address to see which screen to show. The data comes
    from client-api.php.
**********************************************************************/
if (!defined('OSTCLIENTINC'))
    die('Access Denied');

function client_app_shell($vars = array()) {
    global $cfg, $ost;

    $file = ROOT_DIR.'scp/app/client.html';
    if (!is_file($file)) {
        Http::response(500, 'The portal is not built (frontend/: npm run build)');
        exit;
    }
    $page = (string) file_get_contents($file);

    header('Content-Type: text/html; charset=UTF-8');
    header(
        "Content-Security-Policy: " .
        "frame-ancestors " . $cfg->getAllowIframes() . "; " .
        "img-src 'self' data: https://www.gravatar.com http://www.gravatar.com" . ($cfg->allowExternalImages() ? ' https: http:' : '') . "; " .
        "script-src 'self' https://www.google.com https://www.gstatic.com https://www.recaptcha.net https://challenges.cloudflare.com 'unsafe-inline'; " .
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; " .
        "font-src 'self' data: https://fonts.gstatic.com; " .
        "frame-src https://www.google.com https://www.recaptcha.net https://challenges.cloudflare.com; " .
        "object-src 'none'"
    );
    if (($lang = Internationalization::getCurrentLanguage())) {
        $langs = Internationalization::rfc1766(array_unique(array($lang, $cfg->getPrimaryLanguage())));
        header('Content-Language: '.implode(', ', $langs));
    }

    // the look of the page: the classic stylesheets of the portal, one of them for the page at hand
    $script = strtolower(basename($_SERVER['SCRIPT_NAME']));
    $extra = array('login.php' => 'auth', 'account.php' => 'auth', 'profile.php' => 'auth', 'pwreset.php' => 'auth',
        'status.php' => 'status', 'view.php' => 'access');
    $css = array('base', 'layout', 'forms');
    if (isset($extra[$script]))
        $css[] = $extra[$script];
    $head = '';
    foreach ($css as $c)
        $head .= '<link rel="stylesheet" href="'.ROOT_PATH.'css/modern/'.$c.'.css"'
            .(in_array($c, array('auth', 'status', 'access')) ? ' data-sheet="'.$c.'"' : '').'>'."\n";
    $head .= '<link rel="stylesheet" href="'.ROOT_PATH.'css/flags.css">'."\n";
    $head .= '<link rel="stylesheet" href="'.ROOT_PATH.'css/font-awesome.min.css">'."\n";
    $head .= '<link rel="icon" type="image/png" href="'.ROOT_PATH.'images/oscar-favicon-32x32.png" sizes="32x32">'."\n";
    $head .= '<link rel="icon" type="image/png" href="'.ROOT_PATH.'images/oscar-favicon-16x16.png" sizes="16x16">'."\n";
    $title = $cfg->getTitle() ?: 'osTicket :: '.__('Support Ticket System');
    $head .= '<script>window.OST='.json_encode(array('root' => ROOT_PATH, 'page' => $script) + $vars, JSON_HEX_TAG | JSON_HEX_AMP | JSON_UNESCAPED_SLASHES | JSON_UNESCAPED_UNICODE).';</script>'."\n";

    $page = preg_replace('~<title>.*?</title>~is', '<title>'.Format::htmlchars($title).'</title>', $page, 1);
    $page = preg_replace('~</head>~i', str_replace('\\', '\\\\', $head).'</head>', $page, 1);
    echo $page;
}
