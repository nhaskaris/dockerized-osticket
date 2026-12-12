<?php
// Calling convention (assumed global scope):
// $tickets - <QuerySet> with all columns and annotations necessary to
//      render the full page


// Impose visibility constraints
// ------------------------------------------------------------
//filter if limited visibility or if unlimited visibility and in a queue
$ignoreVisibility = $queue->ignoreVisibilityConstraints($thisstaff);
if (!$ignoreVisibility || //limited visibility
   ($ignoreVisibility && ($queue->isAQueue() || $queue->isASubQueue())) //unlimited visibility + not a search
)
    $tickets->filter($thisstaff->getTicketsVisibility());

// do not show children tickets unless agent is doing a search
if ($queue->isAQueue() || $queue->isASubQueue())
    $tickets->filter(Q::any(
            array('ticket_pid' => null, 'flags__hasbit' => TICKET::FLAG_LINKED)));

// Make sure the cdata materialized view is available
TicketForm::ensureDynamicDataView();

// Identify columns of output
$columns = $queue->getColumns();

// Figure out REFRESH url — which might not be accurate after posting a
// response
// Remove some variables from query string.
$qsFilter = ['id'];
if (isset($_REQUEST['a']) && ($_REQUEST['a'] !== 'search'))
    $qsFilter[] = 'a';
$refresh_url = Http::refresh_url($qsFilter);

// Establish the selected or default sorting mechanism
if (isset($_GET['sort']) && is_numeric($_GET['sort'])) {
    $sort = $_SESSION['sort'][$queue->getId()] = array(
        'col' => (int) $_GET['sort'],
        'dir' => (int) $_GET['dir'],
    );
}
elseif (isset($_GET['sort'])
    // Drop the leading `qs-`
    && (strpos($_GET['sort'], 'qs-') === 0)
    && ($sort_id = substr($_GET['sort'], 3))
    && is_numeric($sort_id)
    && ($sort = QueueSort::lookup($sort_id))
) {
    $sort = $_SESSION['sort'][$queue->getId()] = array(
        'queuesort' => $sort,
        'dir' => (int) $_GET['dir'],
    );
}
elseif (isset($_SESSION['sort'][$queue->getId()])) {
    $sort = $_SESSION['sort'][$queue->getId()];
}
elseif ($queue_sort = $queue->getDefaultSort()) {
    $sort = $_SESSION['sort'][$queue->getId()] = array(
        'queuesort' => $queue_sort,
        'dir' => (int) $_GET['dir'] ?? 0,
    );
}

// Handle current sorting preferences

$sorted = false;
foreach ($columns as $C) {
    // Sort by this column ?
    if (isset($sort['col']) && $sort['col'] == $C->id) {
        $tickets = $C->applySort($tickets, $sort['dir']);
        $sorted = true;
    }
}

// Apply queue sort if it's not already sorted by a column
if (!$sorted) {
    // Apply queue sort-dropdown selected preference
    if (isset($sort['queuesort']))
        $sort['queuesort']->applySort($tickets, $sort['dir']);
    else // otherwise sort by created DESC
        $tickets->order_by('-created');
}

// Apply pagination

$page = (isset($_GET['p']) && is_numeric($_GET['p']))?$_GET['p']:1;
$total = $tickets->count();
$pageNav = new Pagenate($total, $page, PAGE_LIMIT);
$tickets = $pageNav->paginateSimple($tickets);

if (isset($tickets->extra['tables'])) {
    // Creative twist here. Create a new query copying the query criteria, sort, limit,
    // and offset. Then join this new query to the $tickets query and clear the
    // criteria, sort, limit, and offset from the outer query.
    $criteria = clone $tickets;
    $criteria->limit(500);
    $criteria->annotations = $criteria->related = $criteria->aggregated =
        $criteria->annotations = $criteria->ordering = [];
    $tickets->constraints = $tickets->extra = [];
    $criteria->extra(array('select' => array('relevance' => 'Z1.relevance')));
    $tickets = $tickets->filter(['ticket_id__in' =>
            $criteria->values_flat('ticket_id')]);
    $tickets->order_by(new SqlCode('relevance'), QuerySet::DESC);
    # Index hint should be used on the $criteria query only
    $tickets->clearOption(QuerySet::OPT_INDEX_HINT);
}

$tickets->distinct('ticket_id');
$Q = $queue->getBasicQuery();

if ($Q->constraints) {
    if (count($Q->constraints) > 1) {
        foreach ($Q->constraints as $value) {
            if (!$value->constraints)
                $empty = true;
        }
    }
}

$count = $total;
$pageNav->setTotal($count);
$pageNav->setURL('tickets.php', $args);
?>

<div class="views-layout">
<?php include 'queue-views-panel.tmpl.php'; ?>
<div class="views-main">
<!-- SEARCH FORM START -->
<div id='basic_search'>
  <div class="pull-right" style="height:25px">
    <span class="valign-helper"></span>
    <?php
    require 'queue-quickfilter.tmpl.php';
    if ($queue->getSortOptions())
        require 'queue-sort.tmpl.php';
    ?>
  </div>
    <form action="tickets.php" method="get" onsubmit="javascript:
  var form = $(this), pending = form.data('searchRequest');
  if (pending && pending.readyState !== 4) return false;
  cancelTicketLookup(this);
  var container = $('#pjax-container'), request;
  var searchError = function(event, xhr, status) {
    if (xhr !== request) return;
    event.preventDefault();
    if (status !== 'abort')
      $.sysAlert(__('Search failed'), __('Please try again.'));
  };
  container.on('pjax:error.searchForm', searchError);
  request = $.pjax({
    url:form.attr('action') + '?' + form.serialize(),
    container:'#pjax-container',
    timeout: 0
  });
  if (!request || !request.always) {
    container.off('pjax:error.searchForm', searchError);
    return false;
  }
  form.data('searchRequest', request);
  var slowNotice = setTimeout(function() {
    if (form.data('searchRequest') === request)
      form.find('.search-status').show();
  }, 10000);
  request.always(function() {
    clearTimeout(slowNotice);
    form.find('.search-status').hide();
    container.off('pjax:error.searchForm', searchError);
    if (form.data('searchRequest') === request)
      form.removeData('searchRequest');
  });
return false;">
    <input type="hidden" name="a" value="search">
    <input type="hidden" name="search-type" value=""/>
    <div class="attached input">
      <input type="text" class="basic-search" data-url="ajax.php/tickets/lookup" name="query"
        autofocus size="30" value="<?php echo Format::htmlchars($_REQUEST['query'] ?? null, true); ?>"
        autocomplete="off" autocorrect="off" autocapitalize="off">
      <button type="submit" class="attached button"><i class="icon-search"></i>
      </button>
    </div>
    <span class="search-status faded" role="status" aria-live="polite"
      style="display:none"><?php echo __('Search is still running. Please wait.'); ?></span>
    <a href="#" onclick="javascript:
        $.dialog('ajax.php/tickets/search', 201);"
        >[<?php echo __('advanced'); ?>]</a>
        <i class="help-tip icon-question-sign" href="#advanced"></i>
    </form>
</div>
<!-- SEARCH FORM END -->

<div class="clear"></div>
<div style="margin-bottom:20px; padding-top:5px;">
    <div class="sticky bar opaque">
        <div class="content">
            <div class="pull-left flush-left">
                <h2><a href="<?php echo $refresh_url; ?>"
                    title="<?php echo __('Refresh'); ?>"><i class="icon-refresh"></i> <?php echo
                    $queue->getName(); ?></a>
                    <?php
                    if (($crit=$queue->getSupplementalCriteria()))
                        echo sprintf('<i class="icon-filter"
                                data-placement="bottom" data-toggle="tooltip"
                                title="%s"></i>&nbsp;',
                                Format::htmlchars($queue->describeCriteria($crit)));
                    ?>
                </h2>
            </div>
            <button type="button" class="list-density" data-density-toggle
                data-l-compact="<?php echo Format::htmlchars(__('Compact list')); ?>"
                data-l-comfy="<?php echo Format::htmlchars(__('Comfortable list')); ?>"
                title="<?php echo Format::htmlchars(__('Compact list')); ?>"
                aria-label="<?php echo Format::htmlchars(__('Compact list')); ?>"><i class="icon-align-justify" aria-hidden="true"></i></button>
            <button type="button" class="list-density list-split" data-split-toggle
                data-l-on="<?php echo Format::htmlchars(__('Split view')); ?>"
                data-l-off="<?php echo Format::htmlchars(__('Single list')); ?>"
                data-l-empty="<?php echo Format::htmlchars(__('Select a ticket to read it here')); ?>"
                data-l-full="<?php echo Format::htmlchars(__('Open in full page')); ?>"
                data-l-close="<?php echo Format::htmlchars(__('Close')); ?>"
                title="<?php echo Format::htmlchars(__('Split view')); ?>"
                aria-label="<?php echo Format::htmlchars(__('Split view')); ?>"><i class="icon-columns" aria-hidden="true"></i></button>
            <div class="configureQ">
                <i class="icon-cog"></i>
                <div class="noclick-dropdown anchor-left">
                    <ul>
                        <li>
                            <a class="no-pjax" href="#"
                              data-dialog="ajax.php/tickets/search/<?php echo
                              urlencode($queue->getId()); ?>"><i
                            class="icon-fixed-width icon-pencil"></i>
                            <?php echo __('Edit'); ?></a>
                        </li>
                        <li>
                            <a class="no-pjax" href="#"
                              data-dialog="ajax.php/tickets/search/create?pid=<?php
                              echo $queue->getId(); ?>"><i
                            class="icon-fixed-width icon-plus-sign"></i>
                            <?php echo __('Add Sub Queue'); ?></a>
                        </li>
<?php

if ($queue->id > 0 && $queue->isOwner($thisstaff)) { ?>
                        <li class="danger">
                            <a class="no-pjax confirm-action" href="#"
                                data-dialog="ajax.php/queue/<?php
                                echo $queue->id; ?>/delete"><i
                            class="icon-fixed-width icon-trash"></i>
                            <?php echo __('Delete'); ?></a>
                        </li>
<?php } ?>
                    </ul>
                </div>
            </div>

          <div class="pull-right flush-right">
            <?php
            // TODO: Respect queue root and corresponding actions
            if ($count) {
                Ticket::agentActions($thisstaff, array('status' => $status ?? null));
            }?>
            </div>
        </div>
    </div>
</div>
<div class="clear"></div>

<form action="?" method="POST" name='tickets' id="tickets">
<?php csrf_token(); ?>
 <input type="hidden" name="a" value="mass_process" >
 <input type="hidden" name="do" id="action" value="" >

<table class="list queue tickets" border="0" cellspacing="1" cellpadding="2" width="940">
  <thead>
    <tr>
<?php
$canManageTickets = $thisstaff->canManageTickets();
if ($canManageTickets) { ?>
        <th style="width:12px"></th>
<?php
}

foreach ($columns as $C) {
    $heading = Format::htmlchars($C->getLocalHeading());
    if ($C->isSortable()) {
        $args = $_GET;
        $dir = $sort['col'] != $C->id ?: ($sort['dir'] ? 'desc' : 'asc');
        $args['dir'] = $sort['col'] != $C->id ?: (int) !$sort['dir'];
        $args['sort'] = $C->id;
        $heading = sprintf('<a href="?%s" class="%s">%s</a>',
            Http::build_query($args), $dir, $heading);
    }
    echo sprintf('<th width="%s" data-id="%d">%s</th>',
        $C->getWidth(), $C->id, $heading);
}
?>
    </tr>
  </thead>
  <tbody>
<?php
foreach ($tickets as $T) {
    echo '<tr>';
    if ($canManageTickets) { ?>
        <td><input type="checkbox" class="ckb" name="tids[]"
            value="<?php echo $T['ticket_id']; ?>" /></td>
<?php
    }
    foreach ($columns as $C) {
        list($contents, $styles) = $C->render($T);
        // label and column kind: the phone layout shows each row as a card (staff-modern.css)
        $attrs = sprintf('data-label="%s" class="c-%s"', Format::htmlchars($C->getLocalHeading()),
            preg_replace('/[^a-z0-9]+/', '-', strtolower((string) $C->primary)));
        if ($style = $styles ? 'style="'.$styles.'"' : '') {
            echo "<td $attrs $style><div $style>$contents</div></td>";
        }
        else {
            echo "<td $attrs>$contents</td>";
        }
    }
    echo '</tr>';
}
?>
  </tbody>
  <tfoot>
    <tr>
      <td colspan="<?php echo count($columns)+1; ?>">
        <?php if ($count && $canManageTickets) {
        echo __('Select');?>:&nbsp;
        <a id="selectAll" href="#ckb"><?php echo __('All');?></a>&nbsp;&nbsp;
        <a id="selectNone" href="#ckb"><?php echo __('None');?></a>&nbsp;&nbsp;
        <a id="selectToggle" href="#ckb"><?php echo __('Toggle');?></a>&nbsp;&nbsp;
        <?php }else{
            echo '<i>';
            echo $ferror?Format::htmlchars($ferror):__('Query returned 0 results.');
            echo '</i>';
        } ?>
      </td>
    </tr>
  </tfoot>
</table>
<script type="text/javascript">
+function() {
  // compact / comfortable rows, remembered in this browser (the choice is applied before paint in the page header)
  function paint() {
    var compact = document.documentElement.getAttribute('data-density') === 'compact';
    $('[data-density-toggle]').each(function() {
      var l = compact ? this.getAttribute('data-l-comfy') : this.getAttribute('data-l-compact');
      this.title = l; this.setAttribute('aria-label', l);
      this.classList.toggle('on', compact);
      this.setAttribute('aria-pressed', compact ? 'true' : 'false');
    });
  }
  paint();
  // ---- split view: the ticket you click opens beside the list (wide screens only) ----
  function splitOn() { return document.documentElement.getAttribute('data-split') === 'on' && window.innerWidth >= 1281; }
  function paintSplit() {
    var on = document.documentElement.getAttribute('data-split') === 'on';
    $('[data-split-toggle]').each(function() {
      var l = on ? this.getAttribute('data-l-off') : this.getAttribute('data-l-on');
      this.title = l; this.setAttribute('aria-label', l);
      this.classList.toggle('on', on); this.setAttribute('aria-pressed', on ? 'true' : 'false');
    });
    if (!on) $('#split-pane').remove();
  }
  function ensurePane() {
    var $p = $('#split-pane');
    if ($p.length) return $p;
    var b = $('[data-split-toggle]').get(0);
    $p = $('<div id="split-pane"><div class="sp-bar"><a class="sp-full" target="_blank" rel="noopener"></a>' +
      '<button type="button" class="sp-close"></button></div><div class="sp-empty"></div></div>');
    $p.find('.sp-full').text(b.getAttribute('data-l-full'));
    $p.find('.sp-close').text('×').attr({title: b.getAttribute('data-l-close'), 'aria-label': b.getAttribute('data-l-close')});
    $p.find('.sp-empty').text(b.getAttribute('data-l-empty'));
    $p.find('.sp-bar').hide();
    $('.views-main').first().append($p);
    return $p;
  }
  function openInPane(a) {
    var $p = ensurePane();
    $('table.queue tbody tr.split-sel').removeClass('split-sel');
    $(a).closest('tr').addClass('split-sel');
    $p.find('.sp-empty').remove();
    $p.find('iframe').remove();
    $p.find('.sp-full').attr('href', a.href);
    $p.find('.sp-bar').show();
    $('<iframe title="" loading="eager"></iframe>').attr('src', a.href).appendTo($p);
  }
  if (document.documentElement.getAttribute('data-split') === 'on' && window.innerWidth >= 1281) ensurePane();
  paintSplit();
  if (!window.__splitBound) {
    window.__splitBound = true;
    document.addEventListener('click', function(e) {
      if (!splitOn() || e.defaultPrevented || e.button || e.metaKey || e.ctrlKey || e.shiftKey) return;
      var a = e.target.closest && e.target.closest('table.queue tbody a[href*="tickets.php?id="]');
      if (!a) return;
      e.preventDefault(); e.stopPropagation();
      openInPane(a);
    }, true);
    $(document).on('click', '[data-split-toggle]', function() {
      var next = document.documentElement.getAttribute('data-split') === 'on' ? 'off' : 'on';
      document.documentElement.setAttribute('data-split', next);
      try { localStorage.setItem('st-split', next); } catch (e) {}
      if (next === 'on' && window.innerWidth >= 1281) ensurePane();
      paintSplit();
    });
    $(document).on('click', '#split-pane .sp-close', function() {
      $('#split-pane iframe').remove(); $('#split-pane .sp-bar').hide();
      $('table.queue tbody tr.split-sel').removeClass('split-sel');
      $('#split-pane').append($('<div class="sp-empty"></div>').text($('[data-split-toggle]').attr('data-l-empty')));
    });
    $(document).on('pjax:end', function() { paintSplit(); if (splitOn()) ensurePane(); });
  }
  if (window.__densityBound) return;
  window.__densityBound = true;
  $(document).on('click', '[data-density-toggle]', function() {
    var next = document.documentElement.getAttribute('data-density') === 'compact' ? 'comfortable' : 'compact';
    document.documentElement.setAttribute('data-density', next);
    try { localStorage.setItem('st-density', next); } catch (e) {}
    paint();
  });
  $(document).on('pjax:end', paint);
}();
</script>

<?php
    if ($count > 0) { //if we actually had any tickets returned.
?>  <div>
      <span class="faded pull-right"><?php echo $pageNav->showing(); ?></span>
<?php
        echo __('Page').':'.$pageNav->getPageLinks().'&nbsp;';
        ?>
        <a href="#tickets/export/<?php echo $queue->getId(); ?>"
        id="queue-export" class="no-pjax export"
            ><?php echo __('Export'); ?></a>
        <i class="help-tip icon-question-sign" href="#export"></i>
<?php if (!empty($canGenerateTestTickets)) { ?>
        <form action="tickets.php" method="POST" style="display:inline-block; margin-left:10px;">
            <?php csrf_token(); ?>
            <input type="hidden" name="a" value="generate_test_tickets" />
            <input type="hidden" name="queue" value="<?php echo Format::htmlchars($_REQUEST['queue'] ?? ''); ?>" />
            <input type="hidden" name="generate_count" value="100" />
            <input type="hidden" name="confirm_generate_text" value="" />
            <input type="hidden" name="confirm_generate_count" value="" />
            <button type="submit" class="button" onclick="var c=window.prompt('<?php echo Format::htmlchars(__('How many test tickets should be generated? Enter a number from 100 to 200.'), true); ?>','100'); if (c===null) return false; c=parseInt(c,10); if (isNaN(c) || c<100 || c>200) { window.alert('<?php echo Format::htmlchars(__('Please enter a valid number between 100 and 200.'), true); ?>'); return false; } var t=window.prompt('<?php echo Format::htmlchars(__('Type GENERATE to confirm this operation.'), true); ?>',''); if (t===null) return false; t=t.replace(/^\s+|\s+$/g,''); if (t!=='GENERATE') { window.alert('<?php echo Format::htmlchars(__('Confirmation text did not match.'), true); ?>'); return false; } var v=window.prompt('<?php echo Format::htmlchars(__('Re-enter the same ticket count to continue.'), true); ?>', String(c)); if (v===null) return false; v=parseInt(v,10); if (isNaN(v) || v!==c) { window.alert('<?php echo Format::htmlchars(__('Ticket count confirmation did not match.'), true); ?>'); return false; } this.form.generate_count.value=c; this.form.confirm_generate_text.value=t; this.form.confirm_generate_count.value=v; return true;"><?php echo __('Generate Test Tickets'); ?></button>
        </form>
<?php } ?>
    </div>
<?php
    } ?>
</form>
</div><!-- /.views-main -->
</div><!-- /.views-layout -->
