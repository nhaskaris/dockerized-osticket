<?php
/*********************************************************************
    updates.php

    Admin actions for the "new version available" notice
**********************************************************************/
require('staff.inc.php');
require_once(INCLUDE_DIR.'class.updatecheck.php');
if (!$thisstaff->isAdmin()) Http::redirect('index.php');
if ($_POST) {
    if (!$ost->checkCSRFToken())
        Http::response(400, __('Valid CSRF Token Required'));
    switch ($_POST['do'] ?? '') {
    case 'save':
        UpdateCheck::setEnabled(!empty($_POST['update_check']));
        break;
    case 'check':
        UpdateCheck::check(true);
        break;
    }
}
if (($_POST['back'] ?? '') == 'about')
    Http::redirect('system.php#helpdesk-version');
Http::redirect('settings.php?t=system#update-check');
