<?php
require_once INCLUDE_DIR.'class.dashstats.php';
$report = new OverviewReport($_POST['start'], $_POST['period']);
$plots = $report->getPlotData();

// KPI cards: totals and sparklines taken from the same plot data as the chart
$kpiSeries = array();
foreach ((array) $plots['plots'] as $name => $values)
    $kpiSeries[strtolower($name)] = array_map('intval', (array) $values);
function dash_sparkline($values, $w = 120, $h = 36) {
    $n = count($values);
    if ($n < 2)
        return '<svg class="spark" viewBox="0 0 '.$w.' '.$h.'" aria-hidden="true"><line x1="0" y1="'.($h-2).'" x2="'.$w.'" y2="'.($h-2).'"/></svg>';
    $max = max(1, max($values));
    $pts = array();
    foreach (array_values($values) as $i => $v)
        $pts[] = round($i * ($w - 2) / ($n - 1) + 1, 1) . ',' . round($h - 3 - ($v / $max) * ($h - 8), 1);
    return '<svg class="spark" viewBox="0 0 '.$w.' '.$h.'" preserveAspectRatio="none" aria-hidden="true"><polyline points="'.implode(' ', $pts).'"/></svg>';
}
$kpis = array(
    array('created',  __('Created'),  'kpi-blue'),
    array('closed',   __('Closed'),   'kpi-green'),
    array('overdue',  __('Overdue'),  'kpi-red'),
    array('reopened', __('Reopened'), 'kpi-amber'),
);

?>
<script type="text/javascript" src="js/raphael-min.js?53339df"></script>
<script type="text/javascript" src="js/g.raphael.js?53339df"></script>
<script type="text/javascript" src="js/g.line-min.js?53339df"></script>
<script type="text/javascript" src="js/g.dot-min.js?53339df"></script>
<script type="text/javascript" src="js/dashboard.inc.js?53339df"></script>

<link rel="stylesheet" type="text/css" href="css/dashboard.css?53339df"/>

<form method="post" action="dashboard.php">
<div id="basic_search">
    <div style="min-height:25px;">
        <!--<p><?php //echo __('Select the starting time and period for the system activity graph');?></p>-->
            <?php echo csrf_token(); ?>
            <label>
                <?php echo __( 'Report timeframe'); ?>:
                <input type="text" class="dp input-medium search-query"
                    name="start" placeholder="<?php echo __('Last month');?>"
                    value="<?php
                        echo Format::htmlchars($report->getStartDate());
                    ?>" />
            </label>
            <label>
                <?php echo __('period');?>:
                <select name="period">
                    <?php foreach ($report::$end_choices as $val=>$desc)
                            echo "<option value='$val'>" . __($desc) . "</option>"; ?>
                </select>
            </label>
            <button class="green button action-button muted" type="submit">
                <?php echo __( 'Refresh');?>
            </button>
            <i class="help-tip icon-question-sign" href="#report_timeframe"></i>
    </div>
</div>
<div class="clear"></div>

<div class="dash-kpis">
<?php foreach ($kpis as $k) {
    $vals = isset($kpiSeries[$k[0]]) ? $kpiSeries[$k[0]] : array();
    $total = array_sum($vals);
    $last = $vals ? end($vals) : 0; ?>
    <div class="dash-kpi <?php echo $k[2]; ?>">
        <div class="kpi-label"><?php echo Format::htmlchars($k[1]); ?></div>
        <div class="kpi-row">
            <div class="kpi-value"><?php echo (int) $total; ?></div>
            <?php echo dash_sparkline($vals); ?>
        </div>
        <div class="kpi-sub"><?php echo sprintf(__('%d on the last day'), $last); ?></div>
    </div>
<?php } ?>
</div>

<?php
$range = in_array($_GET['range'] ?? '30', array('7', '30', '90')) ? (int) ($_GET['range'] ?? 30) : 30;
$cur = DashStats::metrics($range);
$prev = DashStats::metrics($range, $range);
$statuses = DashStats::byStatus();
$weekday = DashStats::breachesByWeekday($range);
$sources = DashStats::bySource($range);
$agents = DashStats::agents($range);
$h = function($v) { return Format::htmlchars($v); };
// change vs the previous period of the same length; $lowerBetter flips good/bad
$delta = function($now, $before, $lowerBetter, $points = false) {
    if ($now === null || $before === null || ($before == 0 && !$points)) return '<span class="kpi-delta flat">–</span>';
    $d = $points ? $now - $before : 100 * ($now - $before) / $before;
    if (abs($d) < 0.05) return '<span class="kpi-delta flat">0'.($points ? ' pts' : '%').'</span>';
    $good = ($d < 0) == $lowerBetter;
    return '<span class="kpi-delta '.($good ? 'good' : 'bad').'">'.($d > 0 ? '↑' : '↓').' '.round(abs($d), 1).($points ? ' pts' : '%').'</span>';
};
$maxStatus = max(1, $statuses ? max(array_column($statuses, 'n')) : 1);
$maxDay = max(1, max($weekday));
$maxAgent = max(1, $agents ? max(array_map(function($a) { return $a['open_n'] + $a['closed_n']; }, $agents)) : 1);
$maxSrc = max(1, $sources ? max(array_column($sources, 'n')) : 1);
$days = array(__('Mon'), __('Tue'), __('Wed'), __('Thu'), __('Fri'), __('Sat'), __('Sun'));
?>
<div class="dash-rangebar">
    <span><?php echo __('Performance over'); ?></span>
    <nav class="dash-seg" aria-label="<?php echo __('Time range'); ?>">
    <?php foreach (array(7 => __('7 days'), 30 => __('30 days'), 90 => __('90 days')) as $r => $l)
        echo '<a href="dashboard.php?range='.$r.'"'.($range == $r ? ' class="on" aria-current="true"' : '').'>'.$l.'</a>'; ?>
    </nav>
    <span class="dash-note"><?php echo __('Compared with the previous period of the same length.'); ?></span>
</div>
<div class="dash-kpis">
    <div class="dash-kpi kpi-blue">
        <div class="kpi-label"><?php echo __('Avg first response'); ?></div>
        <div class="kpi-row"><div class="kpi-value"><?php echo $h(DashStats::duration($cur['resp'])); ?></div></div>
        <div class="kpi-sub"><?php echo $delta($cur['resp'], $prev['resp'], true); ?> <?php echo __('vs previous'); ?></div>
    </div>
    <div class="dash-kpi kpi-green">
        <div class="kpi-label"><?php echo __('SLA compliance'); ?></div>
        <div class="kpi-row"><div class="kpi-value"><?php echo $cur['sla'] === null ? '–' : $cur['sla'].'%'; ?></div></div>
        <div class="kpi-sub"><?php echo $delta($cur['sla'], $prev['sla'], false, true); ?> <?php echo sprintf(__('of %d tickets with a due date'), $cur['sla_total']); ?></div>
    </div>
    <div class="dash-kpi kpi-amber">
        <div class="kpi-label"><?php echo __('Reopen rate'); ?></div>
        <div class="kpi-row"><div class="kpi-value"><?php echo $cur['reopen'] === null ? '–' : $cur['reopen'].'%'; ?></div></div>
        <div class="kpi-sub"><?php echo $delta($cur['reopen'], $prev['reopen'], true, true); ?> <?php echo __('of closed tickets'); ?></div>
    </div>
    <div class="dash-kpi kpi-blue">
        <div class="kpi-label"><?php echo __('Tickets created'); ?></div>
        <div class="kpi-row"><div class="kpi-value"><?php echo (int) $cur['created']; ?></div></div>
        <div class="kpi-sub"><?php echo $delta($cur['created'], $prev['created'], false); ?> <?php echo sprintf(__('%d closed'), $cur['closed']); ?></div>
    </div>
</div>

<div class="dash-grid2">
    <div class="dash-card">
        <div class="dash-card-head"><h2><?php echo __('Tickets by status'); ?></h2></div>
        <?php foreach ($statuses as $r) { ?>
        <div class="hbar"><span class="hb-name"><?php echo $h(__($r['name'])); ?></span>
            <span class="hb-track"><span class="hb-fill st-<?php echo $h($r['state']); ?>" style="width:<?php echo round(100 * $r['n'] / $maxStatus); ?>%"></span></span>
            <span class="hb-val"><?php echo (int) $r['n']; ?></span></div>
        <?php } if (!$statuses) echo '<p class="dash-sub">'.__('No tickets yet.').'</p>'; ?>
    </div>
    <div class="dash-card">
        <div class="dash-card-head"><h2><?php echo __('SLA breaches by weekday'); ?></h2></div>
        <div class="vbars" role="img" aria-label="<?php echo $h(implode(', ', array_map(function($d, $n) { return "$d $n"; }, $days, $weekday))); ?>">
        <?php foreach ($weekday as $i => $n) { ?>
            <div class="vb"><span class="vb-val"><?php echo (int) $n; ?></span>
                <span class="vb-bar" style="height:<?php echo $n ? max(4, round(70 * $n / $maxDay)) : 0; ?>%"></span>
                <span class="vb-lbl"><?php echo $h($days[$i]); ?></span></div>
        <?php } ?>
        </div>
        <p class="dash-sub"><?php echo sprintf(__('Overdue events in the last %d days.'), $range); ?></p>
    </div>
    <div class="dash-card">
        <div class="dash-card-head"><h2><?php echo __('Workload per agent'); ?></h2></div>
        <?php foreach ($agents as $a) { ?>
        <div class="hbar"><span class="hb-name"><?php echo $h($a['name']); ?></span>
            <span class="hb-track"><span class="hb-fill st-open" style="width:<?php echo round(100 * $a['open_n'] / $maxAgent); ?>%"></span><span class="hb-fill st-closed" style="width:<?php echo round(100 * $a['closed_n'] / $maxAgent); ?>%"></span></span>
            <span class="hb-val"><?php echo (int) $a['open_n'] + (int) $a['closed_n']; ?></span></div>
        <?php } ?>
        <p class="dash-sub"><span class="key st-open"></span> <?php echo __('Open now'); ?> &nbsp; <span class="key st-closed"></span> <?php echo sprintf(__('Closed in last %d days'), $range); ?></p>
    </div>
    <div class="dash-card">
        <div class="dash-card-head"><h2><?php echo __('Tickets by channel'); ?></h2></div>
        <?php foreach ($sources as $r) { ?>
        <div class="hbar"><span class="hb-name"><?php echo $h(__($r['name'])); ?></span>
            <span class="hb-track"><span class="hb-fill st-open" style="width:<?php echo round(100 * $r['n'] / $maxSrc); ?>%"></span></span>
            <span class="hb-val"><?php echo (int) $r['n']; ?></span></div>
        <?php } if (!$sources) echo '<p class="dash-sub">'.sprintf(__('No tickets created in the last %d days.'), $range).'</p>'; ?>
    </div>
</div>

<div class="dash-card">
    <div class="dash-card-head"><h2><?php echo __('Agent performance'); ?></h2></div>
    <div class="dash-tablewrap">
    <table class="dash-agents">
        <thead><tr><th><?php echo __('Agent'); ?></th><th><?php echo __('Open now'); ?></th><th><?php echo __('Closed'); ?></th><th><?php echo __('Replies'); ?></th><th><?php echo __('Avg first response'); ?></th></tr></thead>
        <tbody>
        <?php foreach ($agents as $a) { ?>
        <tr><th scope="row"><?php echo $h($a['name']); ?></th><td data-l="<?php echo __('Open now'); ?>"><?php echo (int) $a['open_n']; ?></td><td data-l="<?php echo __('Closed'); ?>"><?php echo (int) $a['closed_n']; ?></td><td data-l="<?php echo __('Replies'); ?>"><?php echo (int) $a['replies']; ?></td><td data-l="<?php echo __('Avg first response'); ?>"><?php echo $h(DashStats::duration($a['resp'])); ?></td></tr>
        <?php } ?>
        </tbody>
    </table>
    </div>
    <p class="dash-sub"><?php echo __('Customer satisfaction (CSAT) is not collected by osTicket, so it is not shown.'); ?></p>
</div>

<div class="dash-card">
    <div class="dash-card-head">
        <h2><?php echo __('Ticket Activity');
            ?>&nbsp;<i class="help-tip icon-question-sign" href="#ticket_activity"></i></h2>
        <div id="line-chart-legend"></div>
    </div>
    <div id="line-chart-here" style="height:300px"></div>
</div>

<div class="dash-card">
<div class="dash-card-head">
<h2><?php echo __('Statistics'); ?>&nbsp;<i class="help-tip icon-question-sign" href="#statistics"></i></h2>
</div>
<p class="dash-sub"><?php echo __('Statistics of tickets organized by department, help topic, and agent.');?>
<b><?php echo __('Range: '); ?></b>
  <?php
  $range = array();
  foreach ($report->getDateRange() as $date)
  {
    $date = str_ireplace('FROM_UNIXTIME(', '',$date);
    $date = str_ireplace(')', '',$date);
    $date = new DateTime('@'.$date);
    $date->setTimeZone(new DateTimeZone($cfg->getTimezone()));
    $timezone = $date->format('e');
    $range[] = $date->format('F j, Y');
  }
  echo __($range[0] . ' - ' . $range[1] .  ' (' . Format::timezone($timezone) . ')');
?></p>

<ul class="clean tabs">
<?php
$first = true;
$groups = $report->enumTabularGroups();
foreach ($groups as $g=>$desc) { ?>
    <li class="<?php echo $first ? 'active' : ''; ?>"><a href="#<?php echo Format::slugify($g); ?>"
        ><?php echo Format::htmlchars($desc); ?></a></li>
<?php
    $first = false;
} ?>
</ul>

<?php
$first = true;
foreach ($groups as $g=>$desc) {
    $data = $report->getTabularData($g); ?>
    <div class="tab_content <?php echo (!$first) ? 'hidden' : ''; ?>" id="<?php echo Format::slugify($g); ?>">
    <table class="dashboard-stats table"><tbody><tr>
<?php
    foreach ($data['columns'] as $j=>$c) {
      ?>
        <th <?php if ($j === 0) echo 'width="30%" class="flush-left"'; ?>><?php echo Format::htmlchars($c);
        switch ($c) {
          case 'Opened':
            ?>
              <i class="help-tip icon-question-sign" href="#opened"></i>
            <?php
            break;
          case 'Assigned':
            ?>
              <i class="help-tip icon-question-sign" href="#assigned"></i>
            <?php
            break;
            case 'Overdue':
              ?>
                <i class="help-tip icon-question-sign" href="#overdue"></i>
              <?php
              break;
            case 'Closed':
              ?>
                <i class="help-tip icon-question-sign" href="#closed"></i>
              <?php
              break;
            case 'Reopened':
              ?>
                <i class="help-tip icon-question-sign" href="#reopened"></i>
              <?php
              break;
            case 'Deleted':
              ?>
                <i class="help-tip icon-question-sign" href="#deleted"></i>
              <?php
              break;
            case 'Service Time':
              ?>
                <i class="help-tip icon-question-sign" href="#service_time"></i>
              <?php
              break;
            case 'Response Time':
              ?>
                <i class="help-tip icon-question-sign" href="#response_time"></i>
              <?php
              break;
        }
        ?></th>
<?php
    } ?>
    </tr></tbody>
    <tbody>
<?php
    foreach ($data['data'] as $i=>$row) {
        echo '<tr>';
        foreach ($row as $j=>$td) {
            if ($j === 0) { ?>
                <th class="flush-left"><?php echo Format::htmlchars($td); ?></th>
<?php       }
            else { ?>
                <td><?php echo Format::htmlchars($td);
                if ($td) { // TODO Add head map
                }
                echo '</td>';
            }
        }
        echo '</tr>';
    }
    $first = false; ?>
    </tbody></table>
    <div style="margin-top: 5px"><button type="submit" class="link button" name="export"
        value="<?php echo Format::htmlchars($g); ?>">
        <i class="icon-download"></i>
        <?php echo __('Export'); ?></a></div>
    </div>
<?php
}
?>
</div>
</form>
<script>
    $.drawPlots(<?php echo JsonDataEncoder::encode($report->getPlotData()); ?>);
    // Set Selected Period For Dashboard Stats and Export
    <?php if ($report && $report->end) { ?>
        $("div#basic_search select option").each(function(){
            // Remove default selection
            if ($(this)[0].selected)
                $(this).removeAttr('selected');
            // Set the selected period by the option's value (periods equal
            // option's values)
            if ($(this).val() == "<?php echo $report->end; ?>")
                $(this).attr("selected","selected");
        });
    <?php } ?>
</script>
