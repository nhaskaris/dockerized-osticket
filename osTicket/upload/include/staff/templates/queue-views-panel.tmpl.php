<?php
// Views panel shown beside the ticket list.
// Calling convention (assumed global scope):
// $queues - hierarchical queues as returned by CustomQueue::getHierarchicalQueues()
// $queue  - the queue currently displayed
global $thisstaff;

$currentId = $queue ? $queue->getId() : 0;

// One line under the stock queues saying what is in them (queue ids of a standard install)
$viewHints = array(
    1 => __('All open tickets'),
    3 => __('Waiting for the customer'),
    4 => __('Past their due date'),
    5 => __('Assigned to you or your teams'),
    6 => __('Assigned to you'),
    7 => __('Assigned to your teams'),
    8 => __('Resolved and closed'),
);

$renderView = function($q, $children, $depth) use (&$renderView, $currentId, $viewHints) {
    $selected = ($q->getId() == $currentId);
    ?>
    <li class="view-item depth-<?php echo (int) $depth; ?><?php if ($selected) echo ' active'; ?>">
      <a href="<?php echo $q->getHref(); ?>"
         title="<?php echo Format::htmlchars($q->getName()); ?>"
         <?php if ($selected) echo 'aria-current="page"'; ?>>
        <span class="view-name"><?php echo Format::htmlchars($q->getName()); ?><?php
            if (isset($viewHints[$q->getId()]) && !$q->isPrivate())
                echo '<small class="view-hint">'.Format::htmlchars($viewHints[$q->getId()]).'</small>'; ?></span>
        <span class="view-count queue-count" data-queue-id="<?php echo $q->getId(); ?>"></span>
      </a>
    </li>
<?php
    foreach ($children as $_) {
        list($cq, $cchildren) = $_;
        if (!$cq->isPrivate())
            $renderView($cq, $cchildren, $depth + 1);
    }
};
?>
<aside id="views-panel" aria-label="<?php echo __('Views'); ?>">
  <h2><?php echo __('Views'); ?></h2>
  <ul class="views-list">
<?php
foreach ($queues as $_) {
    list($q, $children) = $_;
    if (!$q->isPrivate())
        $renderView($q, $children, 0);
}
?>
  </ul>
<?php
$hasPrivate = false;
foreach ($queues as $_) {
    list($q, $children) = $_;
    if (!$q->isPrivate())
        continue;
    if (!$hasPrivate) {
        $hasPrivate = true; ?>
  <h3><?php echo __('Personal'); ?></h3>
  <ul class="views-list">
<?php }
    $renderView($q, $children, 0);
}
if ($hasPrivate) echo "  </ul>\n";
?>
  <a class="views-add" onclick="javascript:
      $.dialog('ajax.php/tickets/search?parent_id=0', 201);">
    <i class="icon-plus-sign" aria-hidden="true"></i> <?php echo __('Add personal queue'); ?>
  </a>
</aside>
<script type="text/javascript">
+function() {
  // One request fills every count in the panel
  $.ajax({
    url: 'ajax.php/queue/counts',
    dataType: 'json',
    success: function(json) {
      $('#views-panel .view-count').each(function() {
        var v = json['q' + $(this).data('queueId')];
        if (v !== undefined) $(this).text(v);
      });
    }
  });
}();
</script>
