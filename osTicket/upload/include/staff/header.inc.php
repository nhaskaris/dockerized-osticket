<?php
header("Content-Type: text/html; charset=UTF-8");
header(
    "Content-Security-Policy: " .
    "frame-ancestors " . $cfg->getAllowIframes() . "; " .
    "img-src 'self' data: https://www.gravatar.com http://www.gravatar.com; " .
    "script-src 'self' " .
        "https://cdn.quilljs.com " .
        "https://cdn.jsdelivr.net " . 
        "https://www.google.com " .
        "https://www.gstatic.com " .
        "https://www.recaptcha.net " .
        "https://challenges.cloudflare.com " .
        "'unsafe-inline'; " .
    "style-src 'self' 'unsafe-inline' " .
        "https://cdn.quilljs.com " .
        "https://cdn.jsdelivr.net " .
        "https://fonts.googleapis.com; " . // ALLOWS GOOGLE FONT CSS
    "font-src 'self' data: https://fonts.gstatic.com; " . // ALLOWS THE ACTUAL FONT FILES
    "frame-src 'self' " . // 'self': the split view shows a ticket page in a frame
        "https://www.google.com " .
        "https://www.recaptcha.net " .
        "https://challenges.cloudflare.com; " .
    "object-src 'none'"
);

$title = ($ost && ($title=$ost->getPageTitle()))
    ? $title : ('osTicket :: '.__('Staff Control Panel'));

if (!isset($_SERVER['HTTP_X_PJAX'])) { ?>
<!DOCTYPE HTML PUBLIC "-//W3C//DTD HTML 4.01//EN" "http://www.w3.org/TR/html4/strict.dtd">
<html<?php
if (($lang = Internationalization::getCurrentLanguage())
        && ($info = Internationalization::getLanguageInfo($lang))
        && (@$info['direction'] == 'rtl'))
    echo ' dir="rtl" class="rtl"';
if ($lang) {
    echo ' lang="' . Internationalization::rfc1766($lang) . '"';
}

// Dropped IE Support Warning
if (osTicket::is_ie())
    $ost->setWarning(__('osTicket no longer supports Internet Explorer.'));
?>>
<head>
    <meta http-equiv="content-type" content="text/html; charset=UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <meta http-equiv="X-UA-Compatible" content="IE=edge,chrome=1">
    <meta http-equiv="cache-control" content="no-cache" />
    <meta http-equiv="pragma" content="no-cache" />
    <meta http-equiv="x-pjax-version" content="<?php echo GIT_VERSION; ?>">
    <title><?php echo Format::htmlchars($title); ?></title>
    <!--[if IE]>
    <style type="text/css">
        .tip_shadow { display:block !important; }
    </style>
    <![endif]-->
    <script type="text/javascript" src="<?php echo ROOT_PATH; ?>js/jquery-3.7.0.min.js?53339df"></script>
    <script src="https://cdn.quilljs.com/1.3.6/quill.js"></script>
    
    <script type="text/javascript" src="<?php echo ROOT_PATH; ?>js/quill-osticket.js?v=FIX_LAYOUT_1"></script>  
    <link rel="stylesheet" href="<?php echo ROOT_PATH ?>css/thread.css?53339df" media="all"/>
    <script type="text/javascript">
    /* Theme (light / dark / system): set before the CSS paints to avoid a flash. */
    (function() {
      var d = document.documentElement, mq = window.matchMedia ? matchMedia('(prefers-color-scheme: dark)') : null;
      function pref() { try { return localStorage.getItem('st-theme') || 'system'; } catch (e) { return 'system'; } }
      function get(k, def) { try { return localStorage.getItem(k) || def; } catch (e) { return def; } }
      function apply() {
        var p = pref(), base = p === 'contrast' ? 'light' : p;
        d.setAttribute('data-theme', base === 'system' ? (mq && mq.matches ? 'dark' : 'light') : base);
        d.setAttribute('data-theme-pref', p);
        d.setAttribute('data-preset', get('st-preset', 'blue'));
        d.setAttribute('data-contrast', (p === 'contrast' || get('st-contrast', '0') === '1') ? '1' : '0');
        var osReduce = window.matchMedia && matchMedia('(prefers-reduced-motion: reduce)').matches;
        d.setAttribute('data-motion', get('st-motion', osReduce ? 'reduce' : 'full'));
      }
      try { d.setAttribute('data-rail', localStorage.getItem('st-rail') || (window.innerWidth >= 1181 ? 'wide' : 'narrow')); } catch (e) { d.setAttribute('data-rail', 'narrow'); }
      try { if (window.top !== window.self) d.classList.add('embedded'); } catch (e) { d.classList.add('embedded'); }
      try { d.setAttribute('data-split', localStorage.getItem('st-split') === 'on' ? 'on' : 'off'); } catch (e) {}
      try { d.setAttribute('data-density', localStorage.getItem('st-density') === 'compact' ? 'compact' : 'comfortable'); } catch (e) {}
      window.stSetTheme = function(p) { try { localStorage.setItem('st-theme', p); } catch (e) {} apply(); };
      window.stSetPref = function(k, v) { try { if (v === null) localStorage.removeItem(k); else localStorage.setItem(k, v); } catch (e) {} apply(); };
      apply();
      if (mq && mq.addEventListener) mq.addEventListener('change', apply);
      window.addEventListener('storage', function(e) { if (/^st-/.test(e.key || '')) apply(); });
    })();
    </script>
    <link rel="stylesheet" href="<?php echo ROOT_PATH ?>scp/css/scp.css?53339df" media="all"/>
    <link rel="stylesheet" href="<?php echo ROOT_PATH ?>scp/css/staff-modern.css?v=<?php echo @filemtime(ROOT_DIR.'scp/css/staff-modern.css') ?: 2; ?>" media="all"/>
    <link href="https://cdn.quilljs.com/1.3.6/quill.snow.css" rel="stylesheet">
    <link rel="stylesheet" href="<?php echo ROOT_PATH; ?>css/quill-modern.css?53339df" media="screen"/>
    <link rel="stylesheet" href="<?php echo ROOT_PATH ?>css/typeahead.css?53339df" media="screen"/>
    <link type="text/css" href="<?php echo ROOT_PATH; ?>css/ui-lightness/jquery-ui-1.13.2.custom.min.css?53339df"
         rel="stylesheet" media="screen" />
    <link rel="stylesheet" href="<?php echo ROOT_PATH ?>css/jquery-ui-timepicker-addon.css?53339df" media="all"/>
    <link type="text/css" rel="stylesheet" href="<?php echo ROOT_PATH; ?>css/font-awesome.min.css?53339df"/>
    <!--[if IE 7]>
    <link rel="stylesheet" href="<?php echo ROOT_PATH; ?>css/font-awesome-ie7.min.css?53339df"/>
    <![endif]-->
    <link type="text/css" rel="stylesheet" href="<?php echo ROOT_PATH ?>scp/css/dropdown.css?53339df"/>
    <link type="text/css" rel="stylesheet" href="<?php echo ROOT_PATH; ?>css/loadingbar.css?53339df"/>
    <link type="text/css" rel="stylesheet" href="<?php echo ROOT_PATH; ?>css/flags.css?53339df"/>
    <link type="text/css" rel="stylesheet" href="<?php echo ROOT_PATH; ?>css/select2.min.css?53339df"/>
    <link type="text/css" rel="stylesheet" href="<?php echo ROOT_PATH; ?>css/rtl.css?53339df"/>
    <link type="text/css" rel="stylesheet" href="<?php echo ROOT_PATH ?>scp/css/translatable.css?53339df"/>
    <!-- Favicons -->
    <link rel="icon" type="image/png" href="<?php echo ROOT_PATH ?>images/oscar-favicon-32x32.png" sizes="32x32" />
    <link rel="icon" type="image/png" href="<?php echo ROOT_PATH ?>images/oscar-favicon-16x16.png" sizes="16x16" />

    <?php
    if($ost && ($headers=$ost->getExtraHeaders())) {
        foreach ($headers as $h) {
            // FILTER: STOP the old local quill script from loading
            if (strpos($h, 'quill.min.js') !== false) continue;
            
            echo "\n\t" . $h;
        }
        echo "\n";
    }
    ?>
</head>
<body>
<div id="container">
    <?php
    if($ost->getError())
        echo sprintf('<div id="error_bar">%s</div>', $ost->getError());
    elseif($ost->getWarning())
        echo sprintf('<div id="warning_bar">%s</div>', $ost->getWarning());
    elseif($ost->getNotice())
        echo sprintf('<div id="notice_bar">%s</div>', $ost->getNotice());
    ?>
    <div id="header">
        <p id="info" class="pull-right no-pjax"><?php echo sprintf(__('Welcome, %s.'), '<strong>'.$thisstaff->getFirstName().'</strong>'); ?>
           <?php
            if($thisstaff->isAdmin() && !defined('ADMINPAGE')) { ?>
            | <a href="<?php echo ROOT_PATH ?>scp/admin.php" class="no-pjax"><?php echo __('Admin Panel'); ?></a>
            <?php }else{ ?>
            | <a href="<?php echo ROOT_PATH ?>scp/index.php" class="no-pjax"><?php echo __('Agent Panel'); ?></a>
            <?php } ?>
            | <a href="<?php echo ROOT_PATH ?>scp/profile.php"><?php echo __('Profile'); ?></a>
            | <a href="<?php echo ROOT_PATH ?>scp/logout.php?auth=<?php echo $ost->getLinkToken(); ?>" class="no-pjax"><?php echo __('Log Out'); ?></a>
        </p>
        <?php $darkLogo = $cfg->getStaffDarkLogoId(); ?>
        <a href="<?php echo ROOT_PATH ?>scp/index.php" class="no-pjax<?php if ($darkLogo) echo ' has-dark-logo'; ?>" id="logo">
            <span class="valign-helper"></span>
            <img class="logo-light" src="<?php echo ROOT_PATH ?>scp/logo.php?<?php echo strtotime($cfg->lastModified('staff_logo_id')); ?>" alt="osTicket &mdash; <?php echo __('Customer Support System'); ?>"/>
            <?php if ($darkLogo) { ?>
            <img class="logo-dark" src="<?php echo ROOT_PATH ?>scp/logo.php?dark&amp;<?php echo strtotime($cfg->lastModified('staff_dark_logo_id')); ?>" alt="" aria-hidden="true"/>
            <?php } ?>
        </a>
    </div>
    <div id="pjax-container" class="<?php if ($_POST) echo 'no-pjax'; ?>">
<?php } else {
    header('X-PJAX-Version: ' . GIT_VERSION);
    if ($pjax = $ost->getExtraPjax()) { ?>
    <script type="text/javascript">
    <?php foreach (array_filter($pjax) as $s) echo $s.";"; ?>
    </script>
    <?php }
    foreach ($ost->getExtraHeaders() as $h) {
        // FILTER: Do not print the old quill.min.js if osTicket tries to inject it
        if (strpos($h, 'quill.min.js') !== false) continue;
        
        if (strpos($h, '<script ') !== false)
            echo $h;
    } ?>
    <title><?php echo ($ost && ($title=$ost->getPageTitle()))?$title:'osTicket :: '.__('Staff Control Panel'); ?></title><?php
} # endif X_PJAX ?>
    <ul id="nav">
<?php include STAFFINC_DIR . "templates/navigation.tmpl.php"; ?>
    </ul>
    <?php include STAFFINC_DIR . "templates/sub-navigation.tmpl.php"; ?>

        <div id="content">
        <?php if(isset($errors['err'])) { ?>
            <div id="msg_error"><?php echo $errors['err']; ?></div>
        <?php }elseif($msg) { ?>
            <div id="msg_notice"><?php echo $msg; ?></div>
        <?php }elseif($warn) { ?>
            <div id="msg_warning"><?php echo $warn; ?></div>
        <?php }
        foreach (Messages::getMessages() as $M) { ?>
            <div class="<?php echo strtolower($M->getLevel()); ?>-banner"><?php
                echo (string) $M; ?></div>
<?php   } ?>
