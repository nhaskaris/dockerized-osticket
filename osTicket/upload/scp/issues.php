<?php
/*********************************************************************
    issues.php

    Issues and system status (agent side)
**********************************************************************/
require('staff.inc.php');
require_once(INCLUDE_DIR.'class.issue.php');
Issue::ensureSchema();

$errors = array();
$id = (int) ($_REQUEST['id'] ?? 0);
$a = $_REQUEST['a'] ?? '';
$issue = $id ? Issue::get($id) : null;
if ($id && !$issue)
    Http::redirect('issues.php');
// Agents can fix their own updates; administrators can fix any
$upd = null;
if ($issue && ($uid = (int) ($_REQUEST['uid'] ?? 0))) {
    $upd = Issue::getUpdate($uid);
    if (!$upd || $upd['issue_id'] != $issue['id'])
        $upd = null;
}
$canTouch = function($u) use ($thisstaff) {
    return $u && ($thisstaff->isAdmin() || $u['staff_id'] == $thisstaff->getId());
};

if ($_POST) {
    if (!$ost->checkCSRFToken()) {
        Http::response(400, __('Valid CSRF Token Required'));
    }
    $do = $_POST['do'] ?? '';
    switch ($do) {
    case 'notify-test':
        if ($thisstaff->isAdmin()) {
            $to = $thisstaff->getEmail();
            if (Issue::mail($to, __('Test: status notifications'), __("This is a test of the status page email notifications. If you can read it, subscribers can be emailed too.")))
                $msg = sprintf(__('A test email was handed to the mail system for %s. Check that inbox (and spam).'), $to);
            else
                $errors['err'] = sprintf(__('The test email could not be sent: %s'), Issue::lastMail()['error'] ?? '');
        }
        break;
    case 'visibility':
        if ($thisstaff->isAdmin()) {
            Issue::setPublic(!empty($_POST['status_public']));
            $msg = Issue::isPublic() ? __('The status page is visible to end users.') : __('The status page is hidden from end users.');
        }
        break;
    case 'create':
        $title = trim($_POST['title'] ?? '');
        if ($title === '')
            $errors['title'] = __('A title is required');
        elseif (Issue::services() && !array_filter((array) ($_POST['services'] ?? array())))
            $errors['services'] = __('Choose the system this issue affects');
        else {
            $nid = Issue::create($title, trim($_POST['description'] ?? ''),
                $_POST['severity'] ?? 'minor', $thisstaff->getId(),
                (array) ($_POST['services'] ?? array()));
            if (trim($_POST['description'] ?? '') !== '')
                Issue::addUpdate($nid, trim($_POST['description']), true, 'investigating', $thisstaff->getId());
            Http::redirect('issues.php?id='.$nid);
        }
        $a = 'new';
        break;
    case 'update':
        $body = trim($_POST['body'] ?? '');
        $stage = $_POST['stage'] ?? '';
        if ($issue && ($body !== '' || ($stage && $stage != $issue['stage']))) {
            if ($body === '') $body = sprintf(__('Status changed to %s'), Issue::stageLabel($stage));
            Issue::addUpdate($id, $body, !empty($_POST['is_public']), $stage ?: null, $thisstaff->getId());
        }
        Http::redirect('issues.php?id='.$id);
        break;
    case 'edit':
        $title = trim($_POST['title'] ?? '');
        if ($issue && $title !== '') {
            Issue::edit($id, $title, $_POST['severity'] ?? 'minor', array_map('intval', (array) ($_POST['services'] ?? array())));
            Http::redirect('issues.php?id='.$id);
        }
        $errors['title'] = __('A title is required');
        $a = 'edit';
        break;
    case 'delete-issue':
        if ($issue && $thisstaff->isAdmin()) {
            Issue::delete($id);
            Http::redirect('issues.php');
        }
        Http::redirect('issues.php?id='.$id);
        break;
    case 'update-edit':
        $body = trim($_POST['body'] ?? '');
        if ($issue && $canTouch($upd) && $body !== '') {
            Issue::editUpdate($upd['id'], $body, !empty($_POST['is_public']));
            Http::redirect('issues.php?id='.$id);
        }
        $errors['body'] = __('The update cannot be empty');
        $a = 'editupdate';
        break;
    case 'update-delete':
        if ($issue && $canTouch($upd))
            Issue::deleteUpdate($upd['id']);
        Http::redirect('issues.php?id='.$id);
        break;
    case 'check-save':
        if ($thisstaff->isAdmin())
            Issue::saveCheck((int) $_POST['service_id'], $_POST['check_type'] ?? '', $_POST['check_target'] ?? '',
                $_POST['check_expect'] ?? '', !empty($_POST['check_auto']));
        Http::redirect('issues.php?a=services');
        break;
    case 'check-run':
        Issue::runCheck((int) $_POST['service_id']);
        Http::redirect('issues.php?a=services');
        break;
    case 'service-add':
    case 'service-state':
    case 'service-delete':
    case 'service-move':
        if ($thisstaff->isAdmin()) {
            if ($do == 'service-add' && trim($_POST['name'] ?? '') !== '')
                Issue::addService(trim($_POST['name']), trim($_POST['description'] ?? ''));
            elseif ($do == 'service-state')
                Issue::setServiceState((int) $_POST['service_id'], $_POST['state'] ?? '');
            elseif ($do == 'service-move')
                Issue::moveService((int) $_POST['service_id'], ($_POST['dir'] ?? '') == 'up' ? -1 : 1);
            elseif ($do == 'service-delete')
                Issue::deleteService((int) $_POST['service_id']);
        }
        Http::redirect('issues.php?a=services');
        break;
    }
}

$nav->setTabActive('issues');
$page = 'issues.inc.php';
require(STAFFINC_DIR.'header.inc.php');
require(STAFFINC_DIR.$page);
include(STAFFINC_DIR.'footer.inc.php');
