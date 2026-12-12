<?php
if (!defined('OSTSTAFFINC') || !$thisstaff || !$thisstaff->isStaff()) die('Access Denied');
$h = function($s) { return Format::htmlchars((string) $s); };
$when = function($ts) { return $ts ? Format::datetime($ts) : ''; };
$services = Issue::services();
$staffName = function($id) {
    static $c = array();
    if (!$id) return __('System');
    if (!isset($c[$id])) $c[$id] = ($s = Staff::lookup($id)) ? $s->getName() : __('Agent');
    return (string) $c[$id];
};
$stageBadge = function($stage) use ($h) {
    return '<span class="issue-badge stage-'.$h($stage).'">'.$h(Issue::stageLabel($stage)).'</span>';
};
$sevBadge = function($sev) use ($h) {
    return '<span class="issue-badge sev-'.$h($sev).'">'.$h(Issue::severityLabel($sev)).'</span>';
};
?>
<div class="issues-page">
<div class="issues-head">
    <h2><?php echo __('Issues & System Status'); ?></h2>
    <div class="issues-tabs">
        <a href="issues.php?a=new" class="button-link <?php echo $a == 'new' ? 'active' : ''; ?>"><i class="icon-plus"></i> <?php echo __('New issue'); ?></a>
    </div>
</div>

<?php if ($thisstaff->isAdmin()) { $pub = Issue::isPublic(); ?>
<form method="post" action="issues.php" class="issue-card issue-visibility">
    <?php echo csrf_token(); ?>
    <input type="hidden" name="do" value="visibility">
    <label><input type="checkbox" name="status_public" value="1" <?php echo $pub ? 'checked' : ''; ?> onchange="this.form.submit()">
        <strong><?php echo __('Show the System Status page to end users'); ?></strong></label>
    <span class="issue-vis-note"><?php echo $pub ? __('Visible on the portal, in the menu and by link.') : __('Hidden: the menu link is removed and the page returns "not found". Heartbeat checks and unsubscribe links keep working.'); ?></span>
    <noscript><button type="submit" class="button"><?php echo __('Save'); ?></button></noscript>
</form>
<?php } ?>

<?php if ($thisstaff->isAdmin()) { $cnt = Issue::subscriberCounts(); $lm = Issue::lastMail(); ?>
<form method="post" action="issues.php" class="issue-card issue-visibility issue-mailcheck">
    <?php csrf_token(); ?>
    <input type="hidden" name="do" value="notify-test">
    <strong><?php echo __('Email notifications'); ?></strong>
    <span class="issue-vis-note"><?php
        echo sprintf(__('%1$d confirmed subscriptions (%2$d addresses), %3$d waiting for confirmation.'), $cnt['confirmed'], $cnt['addresses'], $cnt['pending']);
        if (!empty($lm['time'])) echo ' '.($lm['ok'] ? sprintf(__('Last email sent %s.'), $h($when(date('Y-m-d H:i:s', $lm['time']))))
            : '<span class="error">'.sprintf(__('Last email failed %s: %s'), $h($when(date('Y-m-d H:i:s', $lm['time']))), $h($lm['error'] ?? '')).'</span>');
        else echo ' '.__('No email has been sent yet.'); ?></span>
    <button type="submit" class="action-button"><?php echo __('Send a test email to me'); ?></button>
    <span class="issue-vis-note"><?php echo __('Uses the same mail settings as the notifications. If it fails, try Admin Panel › Emails › Diagnostic.'); ?></span>
</form>
<?php } ?>

<?php if ($a == 'new') { ?>
<form method="post" action="issues.php" class="issue-card issue-form">
    <?php csrf_token(); ?>
    <input type="hidden" name="do" value="create">
    <label><?php echo __('Title'); ?>
        <input type="text" name="title" maxlength="200" value="<?php echo $h($_POST['title'] ?? ''); ?>" autofocus
            placeholder="<?php echo __('e.g. Email delivery is delayed'); ?>">
        <?php if (!empty($errors['title'])) echo '<span class="error">'.$h($errors['title']).'</span>'; ?>
    </label>
    <label><?php echo __('What is happening?'); ?>
        <textarea name="description" rows="5" placeholder="<?php echo __('Shown to customers as the first update'); ?>"><?php echo $h($_POST['description'] ?? ''); ?></textarea>
    </label>
    <label><?php echo __('Severity'); ?>
        <select name="severity">
            <?php foreach (Issue::$severities as $k => $v)
                echo '<option value="'.$k.'"'.(($_POST['severity'] ?? 'minor') == $k ? ' selected' : '').'>'.$h(__($v)).'</option>'; ?>
        </select>
    </label>
    <fieldset class="issue-services">
        <legend><?php echo __('Affected services'); ?></legend>
        <?php if (!$services) { ?>
            <p class="faded"><?php echo __('No services yet.'); ?> <a href="issues.php?a=services"><?php echo __('Add services'); ?></a></p>
        <?php } foreach ($services as $s) { ?>
            <label class="check"><input type="checkbox" name="services[]" value="<?php echo (int) $s['id']; ?>"
                <?php if (in_array($s['id'], (array) ($_POST['services'] ?? array()))) echo 'checked'; ?>> <?php echo $h($s['name']); ?></label>
        <?php } if (!empty($errors['services'])) echo '<span class="error">'.$h($errors['services']).'</span>'; ?>
    </fieldset>
    <div class="issue-actions">
        <button type="submit" class="action-button"><?php echo __('Create issue'); ?></button>
        <a href="issues.php" class="button-link"><?php echo __('Cancel'); ?></a>
    </div>
</form>

<?php } elseif ($a == 'services') { ?>
<div class="issue-card">
    <h3><?php echo __('Services'); ?></h3>
    <p class="faded"><?php echo __('The systems customers depend on. Set a service to degraded or outage while an issue affects it.'); ?></p>
    <table class="issue-table">
        <thead><tr><th><?php echo __('Service'); ?></th><th><?php echo __('Status'); ?></th><th><?php echo __('Check'); ?></th><th></th></tr></thead>
        <tbody>
        <?php foreach ($services as $n => $s) { ?>
            <tr>
                <td><?php if ($thisstaff->isAdmin() && count($services) > 1) { ?>
                    <span class="svc-order" title="<?php echo __('Change the display order'); ?>">
                    <?php foreach (array('up' => '▲', 'down' => '▼') as $dir => $ch) {
                        if (($dir == 'up' && $n == 0) || ($dir == 'down' && $n == count($services) - 1)) { echo '<span class="mv off">'.$ch.'</span>'; continue; } ?>
                        <form method="post" action="issues.php?a=services" class="inline"><?php csrf_token(); ?>
                            <input type="hidden" name="do" value="service-move"><input type="hidden" name="dir" value="<?php echo $dir; ?>">
                            <input type="hidden" name="service_id" value="<?php echo (int) $s['id']; ?>">
                            <button type="submit" class="mv" aria-label="<?php echo $dir == 'up' ? __('Move up') : __('Move down'); ?>"><?php echo $ch; ?></button></form>
                    <?php } ?></span>
                    <?php } ?>
                    <strong><?php echo $h($s['name']); ?></strong>
                    <?php if ($s['description']) echo '<div class="faded">'.$h($s['description']).'</div>'; ?></td>
                <td>
                    <?php if ($thisstaff->isAdmin()) { ?>
                    <form method="post" action="issues.php" class="inline">
                        <?php csrf_token(); ?>
                        <input type="hidden" name="do" value="service-state">
                        <input type="hidden" name="service_id" value="<?php echo (int) $s['id']; ?>">
                        <select name="state" class="state-<?php echo $h($s['state']); ?>" onchange="this.form.submit()">
                            <?php foreach (Issue::$states as $k => $v)
                                echo '<option value="'.$k.'"'.($s['state'] == $k ? ' selected' : '').'>'.$h(__($v)).'</option>'; ?>
                        </select>
                    </form>
                    <?php } else echo '<span class="issue-badge state-'.$h($s['state']).'">'.$h(Issue::stateLabel($s['state'])).'</span>'; ?>
                </td>
                <td class="check-cell">
                    <?php if ($s['check_type']) {
                        $cls = $s['check_ok'] === null ? 'unknown' : ($s['check_ok'] ? 'ok' : 'fail'); ?>
                        <span class="check-dot <?php echo $cls; ?>"></span>
                        <span class="faded"><?php echo $s['check_last'] ? $h($s['check_msg']).' · '.$h($when($s['check_last'])) : __('Not run yet'); ?></span>
                        <?php if ($s['check_auto'] && $s['auto_state']) echo '<div class="issue-badge state-outage">'.__('Marked down by check').'</div>'; ?>
                        <form method="post" action="issues.php" class="inline">
                            <?php csrf_token(); ?>
                            <input type="hidden" name="do" value="check-run">
                            <input type="hidden" name="service_id" value="<?php echo (int) $s['id']; ?>">
                            <button type="submit" class="link-button" title="<?php echo __('Check now'); ?>"><i class="icon-refresh"></i> <?php echo __('Check now'); ?></button>
                        </form>
                    <?php } else echo '<span class="faded">'.__('Not checked').'</span>'; ?>
                </td>
                <td class="right">
                    <?php if ($thisstaff->isAdmin()) { ?>
                    <form method="post" action="issues.php" class="inline" onsubmit="return confirm('<?php echo __('Remove this service?'); ?>')">
                        <?php csrf_token(); ?>
                        <input type="hidden" name="do" value="service-delete">
                        <input type="hidden" name="service_id" value="<?php echo (int) $s['id']; ?>">
                        <button type="submit" class="link-button" title="<?php echo __('Remove'); ?>"><i class="icon-trash"></i></button>
                    </form>
                    <?php } ?>
                </td>
            </tr>
            <?php if ($thisstaff->isAdmin()) { ?>
            <tr class="check-config-row"><td colspan="4">
                <details>
                    <summary><?php echo __('Configure check'); ?></summary>
                    <form method="post" action="issues.php" class="issue-form check-form">
                        <?php csrf_token(); ?>
                        <input type="hidden" name="do" value="check-save">
                        <input type="hidden" name="service_id" value="<?php echo (int) $s['id']; ?>">
                        <label><?php echo __('How is it checked?'); ?>
                            <select name="check_type">
                                <?php foreach (Issue::$checkTypes as $k => $v)
                                    echo '<option value="'.$k.'"'.($s['check_type'] == $k ? ' selected' : '').'>'.$h(__($v)).'</option>'; ?>
                            </select></label>
                        <label><?php echo __('Address'); ?>
                            <input type="text" name="check_target" maxlength="255" value="<?php echo $h($s['check_target']); ?>"
                                placeholder="https://portal.example.com/health   or   mail.example.com:993"></label>
                        <label><?php echo __('Expected HTTP code, or minutes allowed between heartbeats'); ?>
                            <input type="text" name="check_expect" maxlength="16" value="<?php echo $h($s['check_expect']); ?>" placeholder="200"></label>
                        <label class="check"><input type="checkbox" name="check_auto" value="1" <?php if ($s['check_auto']) echo 'checked'; ?>>
                            <?php echo __('Mark the service as down after two failed checks, and back to operational when it passes again'); ?></label>
                        <?php if ($s['check_type'] == 'heartbeat' && $s['check_token']) { ?>
                            <p class="faded"><?php echo __('Have the monitored system request this address regularly (for example from cron with curl):'); ?>
                                <br><code><?php echo $h(Issue::baseUrl().'/status.php?a=beat&t='.$s['check_token']); ?></code></p>
                        <?php } ?>
                        <button type="submit" class="action-button"><?php echo __('Save check'); ?></button>
                    </form>
                </details>
            </td></tr>
            <?php } ?>
        <?php } if (!$services) echo '<tr><td colspan="4" class="faded">'.__('No services yet.').'</td></tr>'; ?>
        </tbody>
    </table>
    <?php if ($thisstaff->isAdmin()) { ?>
    <form method="post" action="issues.php" class="issue-inline-add">
        <?php csrf_token(); ?>
        <input type="hidden" name="do" value="service-add">
        <input type="text" name="name" maxlength="120" placeholder="<?php echo __('Service name, e.g. Email fetching'); ?>" required>
        <input type="text" name="description" maxlength="255" placeholder="<?php echo __('Short description (optional)'); ?>">
        <button type="submit" class="action-button"><?php echo __('Add service'); ?></button>
    </form>
    <?php } else { ?>
        <p class="faded"><?php echo __('Only administrators can add or change services.'); ?></p>
    <?php } ?>
</div>

<?php } elseif ($issue && $a == 'edit') {
    $mine = array_map(function($r) { return (int) $r['id']; }, Issue::issueServices($issue['id'])); ?>
<form method="post" action="issues.php?id=<?php echo (int) $issue['id']; ?>" class="issue-card issue-form">
    <?php csrf_token(); ?>
    <input type="hidden" name="do" value="edit">
    <h3><?php echo __('Edit issue'); ?></h3>
    <label><?php echo __('Title'); ?>
        <input type="text" name="title" maxlength="200" value="<?php echo $h($_POST['title'] ?? $issue['title']); ?>">
        <?php if (!empty($errors['title'])) echo '<span class="error">'.$h($errors['title']).'</span>'; ?>
    </label>
    <label><?php echo __('Severity'); ?>
        <select name="severity">
            <?php foreach (Issue::$severities as $k => $v)
                echo '<option value="'.$k.'"'.(($_POST['severity'] ?? $issue['severity']) == $k ? ' selected' : '').'>'.$h(__($v)).'</option>'; ?>
        </select>
    </label>
    <fieldset class="issue-services">
        <legend><?php echo __('Affected services'); ?></legend>
        <?php foreach ($services as $s) { ?>
            <label class="check"><input type="checkbox" name="services[]" value="<?php echo (int) $s['id']; ?>"
                <?php if (in_array((int) $s['id'], $_POST ? array_map('intval', (array) ($_POST['services'] ?? array())) : $mine)) echo 'checked'; ?>> <?php echo $h($s['name']); ?></label>
        <?php } ?>
    </fieldset>
    <div class="issue-actions">
        <button type="submit" class="action-button"><?php echo __('Save changes'); ?></button>
        <a href="issues.php?id=<?php echo (int) $issue['id']; ?>" class="button-link"><?php echo __('Cancel'); ?></a>
    </div>
</form>
<?php if ($thisstaff->isAdmin()) { ?>
<form method="post" action="issues.php?id=<?php echo (int) $issue['id']; ?>" class="issue-card issue-danger"
      onsubmit="return confirm('<?php echo __('Delete this issue and all of its updates? This cannot be undone.'); ?>')">
    <?php csrf_token(); ?>
    <input type="hidden" name="do" value="delete-issue">
    <h3><?php echo __('Delete issue'); ?></h3>
    <p class="faded"><?php echo __('Removes the issue, its updates and any subscriptions to it. Use this for issues created by mistake.'); ?></p>
    <button type="submit" class="action-button danger"><?php echo __('Delete issue'); ?></button>
</form>
<?php } ?>

<?php } elseif ($issue && $a == 'editupdate' && $canTouch($upd)) { ?>
<form method="post" action="issues.php?id=<?php echo (int) $issue['id']; ?>" class="issue-card issue-form">
    <?php csrf_token(); ?>
    <input type="hidden" name="do" value="update-edit">
    <input type="hidden" name="uid" value="<?php echo (int) $upd['id']; ?>">
    <h3><?php echo __('Edit update'); ?></h3>
    <textarea name="body" rows="5"><?php echo $h($_POST['body'] ?? $upd['body']); ?></textarea>
    <?php if (!empty($errors['body'])) echo '<span class="error">'.$h($errors['body']).'</span>'; ?>
    <p class="faded"><?php echo __('Editing does not email subscribers again.'); ?></p>
    <div class="issue-update-row">
        <label class="check"><input type="checkbox" name="is_public" value="1" <?php if ($upd['is_public']) echo 'checked'; ?>> <?php echo __('Public update (shown on the status page)'); ?></label>
        <button type="submit" class="action-button"><?php echo __('Save changes'); ?></button>
        <a href="issues.php?id=<?php echo (int) $issue['id']; ?>" class="button-link"><?php echo __('Cancel'); ?></a>
    </div>
</form>

<?php } elseif ($issue) {
    // note: header/nav templates reuse $id, so read it from the issue itself
    $iid = (int) $issue['id'];
    $updates = Issue::updates($iid);
    $affected = Issue::issueServices($iid); ?>
<div class="issue-card">
    <div class="issue-title-row">
        <h3><?php echo $h($issue['title']); ?></h3>
        <div><?php echo $sevBadge($issue['severity']).' '.$stageBadge($issue['stage']); ?>
            <a href="issues.php?id=<?php echo $iid; ?>&amp;a=edit" class="button-link issue-edit"><i class="icon-pencil"></i> <?php echo __('Edit'); ?></a></div>
    </div>
    <div class="faded"><?php echo sprintf(__('Opened %s by %s'), $h($when($issue['created'])), $h($staffName($issue['staff_id']))); ?>
        <?php if ($issue['resolved']) echo ' · '.sprintf(__('Resolved %s'), $h($when($issue['resolved']))); ?></div>
    <?php if ($affected) { ?>
        <div class="issue-affected"><?php echo __('Affects'); ?>:
            <?php foreach ($affected as $s) echo '<span class="issue-chip">'.$h($s['name']).'</span>'; ?></div>
    <?php } ?>
</div>

<form method="post" action="issues.php?id=<?php echo $iid; ?>" class="issue-card issue-form">
    <?php csrf_token(); ?>
    <input type="hidden" name="do" value="update">
    <h3><?php echo __('Post an update'); ?></h3>
    <textarea name="body" rows="4" placeholder="<?php echo __('What changed, what you are doing, any workaround…'); ?>"></textarea>
    <div class="issue-update-row">
        <label><?php echo __('Stage'); ?>
            <select name="stage">
                <?php foreach (Issue::$stages as $k => $v)
                    echo '<option value="'.$k.'"'.($issue['stage'] == $k ? ' selected' : '').'>'.$h(__($v)).'</option>'; ?>
            </select></label>
        <label class="check"><input type="checkbox" name="is_public" value="1" checked> <?php echo __('Public update (shown on the status page)'); ?></label>
        <button type="submit" class="action-button"><?php echo __('Post update'); ?></button>
    </div>
</form>

<div class="issue-card">
    <h3><?php echo __('Timeline'); ?></h3>
    <?php if (!$updates) echo '<p class="faded">'.__('No updates yet.').'</p>'; ?>
    <ol class="issue-timeline">
    <?php foreach ($updates as $u) { ?>
        <li class="<?php echo $u['is_public'] ? 'public' : 'internal'; ?>">
            <div class="meta">
                <strong><?php echo $h($staffName($u['staff_id'])); ?></strong>
                · <?php echo $h($when($u['created'])); ?>
                <?php if ($u['stage']) echo ' '.$stageBadge($u['stage']); ?>
                <?php if (!$u['is_public']) echo ' <span class="issue-badge internal">'.__('Internal').'</span>'; ?>
            </div>
            <div class="body"><?php echo nl2br($h($u['body'])); ?></div>
            <?php if ($canTouch($u)) { ?>
            <div class="issue-update-actions">
                <a href="issues.php?id=<?php echo $iid; ?>&amp;a=editupdate&amp;uid=<?php echo (int) $u['id']; ?>"><?php echo __('Edit'); ?></a>
                <form method="post" action="issues.php?id=<?php echo $iid; ?>" class="inline"
                      onsubmit="return confirm('<?php echo __('Delete this update?'); ?>')">
                    <?php csrf_token(); ?>
                    <input type="hidden" name="do" value="update-delete">
                    <input type="hidden" name="uid" value="<?php echo (int) $u['id']; ?>">
                    <button type="submit" class="link-button"><?php echo __('Delete'); ?></button>
                </form>
            </div>
            <?php } ?>
        </li>
    <?php } ?>
    </ol>
</div>

<?php } else {
    $issues = Issue::listIssues();
    $overall = Issue::overall(); ?>
<div class="issue-banner state-<?php echo $h($overall); ?>">
    <?php echo $overall == 'operational' ? __('All systems operational')
        : ($overall == 'degraded' ? __('Some systems are degraded') : __('Some systems are down')); ?>
</div>
<div class="issue-card">
    <table class="issue-table issue-list">
        <thead><tr><th><?php echo __('Issue'); ?></th><th><?php echo __('Affected system'); ?></th><th><?php echo __('Severity'); ?></th><th><?php echo __('Stage'); ?></th><th><?php echo __('Updated'); ?></th></tr></thead>
        <tbody>
        <?php foreach ($issues as $i) { ?>
            <tr>
                <td><a href="issues.php?id=<?php echo (int) $i['id']; ?>"><strong><?php echo $h($i['title']); ?></strong></a></td>
                <td><?php $sv = Issue::issueServices($i['id']);
                    foreach ($sv as $x) echo '<span class="issue-chip">'.$h($x['name']).'</span> ';
                    if (!$sv) echo '<span class="faded">&mdash;</span>'; ?></td>
                <td><?php echo $sevBadge($i['severity']); ?></td>
                <td><?php echo $stageBadge($i['stage']); ?></td>
                <td class="faded"><?php echo $h($when($i['updated'])); ?></td>
            </tr>
        <?php } if (!$issues) echo '<tr><td colspan="5" class="faded">'.__('No issues have been reported.').'</td></tr>'; ?>
        </tbody>
    </table>
</div>
<?php } ?>
</div>
