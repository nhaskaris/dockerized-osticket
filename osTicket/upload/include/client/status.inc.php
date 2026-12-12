<?php
if (!defined('OSTCLIENTINC')) die('Access Denied');
$h = function($s) { return Format::htmlchars((string) $s); };
$when = function($ts) { return $ts ? Format::datetime($ts) : ''; };
$sevName = array(0 => __('No issues'), 1 => __('Informational'), 2 => __('Minor'), 3 => __('Major'), 4 => __('Critical outage'));

$flash = function() use ($h, &$notice, &$error) {
    if ($notice) echo '<div class="status-flash ok" role="status">'.$h($notice).'</div>';
    if ($error && $GLOBALS['a'] != 'subscribe') echo '<div class="status-flash err" role="alert">'.$h($error).'</div>';
};
$ago = function($ts) {
    if (!$ts) return '';
    $d = max(0, time() - strtotime($ts));
    if ($d < 60) return __('just now');
    if ($d < 3600) return sprintf(_N('%d minute ago', '%d minutes ago', (int) floor($d / 60)), floor($d / 60));
    if ($d < 86400) return sprintf(_N('%d hour ago', '%d hours ago', (int) floor($d / 3600)), floor($d / 3600));
    return sprintf(_N('%d day ago', '%d days ago', (int) floor($d / 86400)), floor($d / 86400));
};
// Small inline icons (decorative: the state is always also written out)
$icon = function($name) {
    $p = array(
        'ok'    => '<circle cx="12" cy="12" r="9"/><path d="M8 12.5l2.7 2.7L16 9.5"/>',
        'warn'  => '<path d="M12 3.5l9 16H3z"/><path d="M12 10v4.5M12 17.6v.1"/>',
        'down'  => '<circle cx="12" cy="12" r="9"/><path d="M9 9l6 6M15 9l-6 6"/>',
        'bell'  => '<path d="M6 16V11a6 6 0 0112 0v5l1.5 2h-15z"/><path d="M10 20a2 2 0 004 0"/>',
        'chev'  => '<path d="M6 9l6 6 6-6"/>',
        'arrow' => '<path d="M9 6l6 6-6 6"/>',
    );
    return '<svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false">'.$p[$name].'</svg>';
};
$subscribeForm = function($issueId=0) use ($h) { $fid = 'sub-email-'.(int) $issueId; ?>
    <form method="post" action="status.php" class="status-subscribe">
        <?php csrf_token(); ?>
        <input type="hidden" name="a" value="subscribe">
        <input type="hidden" name="issue" value="<?php echo (int) $issueId; ?>">
        <label for="<?php echo $fid; ?>"><?php echo $issueId ? __('Get emailed about this issue') : __('Email address'); ?></label>
        <?php if (!$issueId && ($svcs = Issue::services())) { ?>
        <fieldset class="status-sub-services">
            <legend><?php echo __('Which services? Leave all unticked to follow everything.'); ?></legend>
            <?php foreach ($svcs as $sv) { ?>
                <label><input type="checkbox" name="services[]" value="<?php echo (int) $sv['id']; ?>"> <?php echo $h($sv['name']); ?></label>
            <?php } ?>
        </fieldset>
        <?php } ?>
        <?php Signal::send('login.challenge.render', 'status'); ?>
        <div class="row">
            <input id="<?php echo $fid; ?>" type="email" name="email" required maxlength="255" autocomplete="email" placeholder="<?php echo __('you@example.com'); ?>">
            <button type="submit"><?php echo __('Subscribe'); ?></button>
        </div>
    </form>
<?php };
$chips = function($sv) use ($h) {
    $out = '';
    foreach (array_values($sv) as $n => $s) {
        if ($n == 6 && count($sv) > 7)
            $out .= '<details class="chips-more"><summary>'.sprintf(__('+%d more'), count($sv) - 6).'</summary>';
        $out .= '<span class="status-chip">'.$h($s['name']).'</span>';
    }
    return count($sv) > 7 ? $out.'</details>' : $out;
};
$issueRow = function($i, $showResolved=false) use ($h, $when, $chips) {
    $u = Issue::latestPublicUpdate($i['id']);
    $sv = Issue::issueServices($i['id']); ?>
    <div class="status-issue st-<?php echo $h($i['stage']); ?> sv-<?php echo $h($i['severity']); ?>">
        <div class="status-issue-head">
            <a href="status.php?id=<?php echo (int) $i['id']; ?>"><strong><?php echo $h($i['title']); ?></strong></a>
            <span class="head-badges">
                <span class="status-badge stage-<?php echo $h($i['stage']); ?>"><?php echo $h(Issue::stageLabel($i['stage'])); ?></span>
                <span class="status-badge sev-<?php echo $h($i['severity']); ?>"><?php echo $h(Issue::severityLabel($i['severity'])); ?></span>
            </span>
        </div>
        <?php if ($sv) { ?><div class="status-affects"><?php echo __('Affects'); ?>:
            <?php echo $chips($sv); ?></div><?php } ?>
        <?php if ($u) { ?>
            <p class="status-update"><?php echo nl2br($h($u['body'])); ?></p>
            <div class="status-time"><?php echo $h($when($u['created'])); ?></div>
        <?php } ?>
        <?php if ($showResolved && $i['resolved']) { ?>
            <div class="status-time"><?php echo sprintf(__('Resolved %s'), $h($when($i['resolved']))); ?></div>
        <?php } ?>
    </div>
<?php };
?>
<div class="status-page">
<?php $flash();

if ($view == 'message') { ?>
    <p><a href="status.php">&larr; <?php echo __('Back to system status'); ?></a></p>
<?php }

elseif ($view == 'issue') {
    $iid = (int) $issue['id'];
    $pub = array_filter(Issue::updates($iid), function($u) { return $u['is_public']; });
    $sv = Issue::issueServices($iid); ?>
    <p><a href="status.php">&larr; <?php echo __('Back to system status'); ?></a></p>
    <div class="status-card">
        <div class="status-issue-head">
            <h2 style="margin:0"><?php echo $h($issue['title']); ?></h2>
            <span class="status-badge stage-<?php echo $h($issue['stage']); ?>"><?php echo $h(Issue::stageLabel($issue['stage'])); ?></span>
            <span class="status-badge sev-<?php echo $h($issue['severity']); ?>"><?php echo $h(Issue::severityLabel($issue['severity'])); ?></span>
        </div>
        <div class="status-time"><?php echo sprintf(__('Opened %s'), $h($when($issue['created']))); ?>
            <?php if ($issue['resolved']) echo ' · '.sprintf(__('Resolved %s'), $h($when($issue['resolved']))); ?></div>
        <?php if ($sv) { ?><div class="status-affects"><?php echo __('Affects'); ?>:
            <?php echo $chips($sv); ?></div><?php } ?>
    </div>
    <div class="status-card">
        <h2><?php echo __('Updates'); ?></h2>
        <ol class="status-timeline">
        <?php foreach ($pub as $u) { ?>
            <li>
                <div class="status-time"><?php if ($u['stage']) echo '<span class="status-badge stage-'.$h($u['stage']).'">'.$h(Issue::stageLabel($u['stage'])).'</span> '; ?>
                    <?php echo $h($when($u['created'])); ?></div>
                <p class="status-update"><?php echo nl2br($h($u['body'])); ?></p>
            </li>
        <?php } ?>
        </ol>
        <?php if (!$pub) echo '<p class="status-empty">'.__('No updates yet.').'</p>'; ?>
    </div>
    <?php if ($issue['stage'] != 'resolved') { ?><div class="status-card"><?php $subscribeForm($iid); ?></div><?php } ?>
<?php }

else { // overview
    $services = Issue::services();
    $overall = Issue::overall();
    list($active, $unused) = Issue::publicIssues();
    // an open issue always counts as at least "experiencing issues"
    if ($active && $overall == 'operational')
        $overall = 'degraded';
    $range = in_array($_GET['range'] ?? '30', array('7', '30', 'all')) ? ($_GET['range'] ?? '30') : '30';
    $history = Issue::resolvedHistory($range == 'all' ? 0 : (int) $range);
    $title = array(
        'operational' => __('All Systems Operational'),
        'degraded' => __('Some Systems Have Issues'),
        'outage' => __('Some Systems Are Down'),
    );
    $short = array(
        'operational' => __('All systems operational'),
        'degraded' => __('Some systems are experiencing issues'),
        'outage' => __('Some systems are down'),
    );
    $ico = array('operational' => 'ok', 'degraded' => 'warn', 'outage' => 'down');
    $updated = Issue::lastUpdated();
    // 90 days, newest first (Today on the left)
    $health = array_reverse(Issue::dailyHealth(90), true);
    $bad = 0; foreach ($health as $lvl) if ($lvl >= 2) $bad++;
    $barClass = function($lvl) { return $lvl >= 3 ? 'out' : ($lvl == 2 ? 'deg' : ($lvl == 1 ? 'info' : 'ok')); };
    $barLabel = function($lvl) { return $lvl >= 3 ? __('Major outage') : ($lvl == 2 ? __('Degraded') : ($lvl == 1 ? __('Informational') : __('Operational'))); };
    $rangeLink = function($r, $label) use ($range) {
        return '<a href="status.php?range='.$r.'#history"'.($range == (string) $r ? ' class="on" aria-current="true"' : '').'>'.$label.'</a>';
    }; ?>
    <div class="status-strip state-<?php echo $h($overall); ?>" role="status">
        <span class="strip-state"><?php echo $icon($ico[$overall]).' '.$h($short[$overall]); ?></span>
        <?php if ($updated) { ?><span class="strip-time"><?php echo sprintf(__('Last updated %s'), $h($ago($updated))); ?></span><?php } ?>
        <a class="strip-link" href="#services"><?php echo __('View details'); ?> <?php echo $icon('arrow'); ?></a>
    </div>

    <div class="status-hero">
        <div class="hero-icon state-<?php echo $h($overall); ?>"><?php echo $icon($ico[$overall]); ?></div>
        <div class="hero-text">
            <h1 class="state-<?php echo $h($overall); ?>"><?php echo $h($title[$overall]); ?></h1>
            <?php if ($updated) { ?><p><?php echo sprintf(__('Last updated %s'), $h($ago($updated))); ?></p><?php } ?>
        </div>
        <a class="hero-subscribe" href="#subscribe" data-open-subscribe><?php echo $icon('bell'); ?> <?php echo __('Subscribe to Updates'); ?></a>
    </div>

    <h2 class="status-h2"><?php echo __('90-Day Status Timeline'); ?></h2>
    <div class="status-card">
        <div class="bar-ends"><span><?php echo __('Today'); ?></span><span><?php echo __('90 days ago'); ?></span></div>
        <div class="status-bars" role="img" aria-label="<?php echo $h($bad ? sprintf(_N('%d day with an incident in the last 90 days', '%d days with incidents in the last 90 days', $bad), $bad) : __('No incidents in the last 90 days')); ?>">
            <?php foreach ($health as $day => $lvl) echo '<span class="bar '.$barClass($lvl).'" title="'.$h(Format::date($day).' · '.$barLabel($lvl)).'"></span>'; ?>
        </div>
        <ul class="bar-legend">
            <li><span class="bar ok"></span> <?php echo __('Operational'); ?></li>
            <li><span class="bar deg"></span> <?php echo __('Degraded'); ?></li>
            <li><span class="bar out"></span> <?php echo __('Major outage'); ?></li>
        </ul>
        <p class="bar-summary"><?php echo $bad ? sprintf(_N('%d day with an incident in the last 90 days', '%d days with incidents in the last 90 days', $bad), $bad) : __('No incidents in the last 90 days'); ?></p>
    </div>

    <div class="status-cols<?php echo count($services) > 8 ? ' many' : ''; ?>">
        <div class="status-col-main">
            <h2 class="status-h2 sr-only-sm"><?php echo __('Active incidents'); ?></h2>
            <div class="status-card <?php echo $active ? '' : 'empty-ok'; ?>">
            <?php if ($active) { foreach ($active as $i) $issueRow($i); } else { ?>
                <div class="no-incidents">
                    <div class="hero-icon state-operational small"><?php echo $icon('ok'); ?></div>
                    <strong><?php echo __('No active incidents'); ?></strong>
                    <span><?php echo __('All services are operating normally.'); ?></span>
                </div>
            <?php } ?>
            </div>
        </div>
        <div class="status-col-side" id="services">
            <h2 class="status-h2"><?php echo __('System Status'); ?></h2>
            <?php if (!$services) echo '<div class="status-card"><p class="status-empty">'.__('No services are listed yet.').'</p></div>'; ?>
            <?php
            // With many systems, keep the page short: everything that is not operational stays
            // visible, plus the first few operational ones; the rest sit behind "show more".
            $capOk = 6; $okSeen = 0; $shown = array(); $more = array(); $cnt = array('operational' => 0, 'degraded' => 0, 'outage' => 0);
            foreach ($services as $sv) {
                $cnt[$sv['state']] = ($cnt[$sv['state']] ?? 0) + 1;
                if ($sv['state'] != 'operational' || ++$okSeen <= $capOk) $shown[] = $sv; else $more[] = $sv;
            }
            $svcRow = function($sv) use ($h, $icon) { $mine = Issue::activeForService($sv['id']); ?>
            <details class="svc">
                <summary>
                    <span class="svc-dot state-<?php echo $h($sv['state']); ?>"></span>
                    <span class="svc-name"><?php echo $h($sv['name']); ?></span>
                    <span class="svc-state state-<?php echo $h($sv['state']); ?>"><?php echo $h(Issue::stateLabel($sv['state'])); ?></span>
                    <?php echo $icon('chev'); ?>
                </summary>
                <div class="svc-body">
                    <?php if ($sv['description']) echo '<p>'.$h($sv['description']).'</p>'; ?>
                    <?php foreach ($mine as $m) echo '<p><a href="status.php?id='.(int) $m['id'].'">'.$h($m['title']).'</a> <span class="status-badge stage-'.$h($m['stage']).'">'.$h(Issue::stageLabel($m['stage'])).'</span></p>'; ?>
                    <?php if (!$sv['description'] && !$mine) echo '<p class="status-empty">'.__('No known issues.').'</p>'; ?>
                </div>
            </details>
            <?php };
            if (count($services) > 8) { $withIssues = count($services) - $cnt['operational']; ?>
                <p class="svc-summary"><?php echo sprintf(_N('%d system', '%d systems', count($services)), count($services)); ?> &middot;
                    <?php echo sprintf(__('%1$d operational'), $cnt['operational']); ?><?php if ($withIssues) echo ' &middot; '.sprintf(__('%1$d with issues'), $withIssues); ?></p>
            <?php }
            foreach ($shown as $sv) $svcRow($sv);
            if ($more) { ?>
            <details class="svc-more">
                <summary><span class="when-closed"><?php echo sprintf(_N('Show %d more system', 'Show %d more systems', count($more)), count($more)); ?></span>
                    <span class="when-open"><?php echo __('Show fewer'); ?></span></summary>
                <?php foreach ($more as $sv) $svcRow($sv); ?>
            </details>
            <?php } ?>
        </div>
    </div>

    <div class="status-history-head" id="history">
        <h2 class="status-h2"><?php echo __('Incident History'); ?></h2>
        <nav class="seg" aria-label="<?php echo __('Time range'); ?>">
            <?php echo $rangeLink('7', __('7 days')).$rangeLink('30', __('30 days')).$rangeLink('all', __('All')); ?>
        </nav>
    </div>
    <div class="status-card">
        <?php foreach ($history as $i) $issueRow($i, true); ?>
        <?php if (!$history) echo '<p class="status-empty">'.__('No resolved incidents in this period.').'</p>'; ?>
    </div>

    <dialog id="subscribe-dialog" class="status-dialog" aria-labelledby="sub-title"<?php if ($a == 'subscribe' && $error) echo ' data-open="1"'; ?>>
        <div class="dlg-inner" id="subscribe">
            <div class="dlg-head">
                <h2 id="sub-title"><?php echo __('Subscribe to updates'); ?></h2>
                <button type="button" class="dlg-close" data-close aria-label="<?php echo __('Close'); ?>">&times;</button>
            </div>
            <p class="dlg-sub"><?php echo __('We will email you when something changes. You confirm your address first, and every message has an unsubscribe link.'); ?></p>
            <?php if ($error && $a == 'subscribe') echo '<div class="status-flash err" role="alert">'.$h($error).'</div>'; ?>
            <?php $subscribeForm(0); ?>
        </div>
    </dialog>
    <noscript><style>#subscribe-dialog{display:block;position:static;margin:0 auto 36px;max-width:none;box-shadow:none}.dlg-close{display:none}</style></noscript>
    <script>
    (function () {
        var d = document.getElementById('subscribe-dialog');
        if (!d || !d.showModal) return;
        [].forEach.call(document.querySelectorAll('[data-open-subscribe]'), function (b) {
            b.addEventListener('click', function (e) { e.preventDefault(); d.showModal(); });
        });
        d.querySelector('[data-close]').addEventListener('click', function () { d.close(); });
        // a click on the dimmed area (the dialog box itself, outside its content) closes it
        d.addEventListener('click', function (e) { if (e.target === d) d.close(); });
        if (d.dataset.open) d.showModal();
    })();
    </script>
<?php } ?>
</div>
