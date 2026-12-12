<?php
$sort = 'id';
if ($options['sort'] && !strcasecmp($options['sort'], 'DESC'))
    $sort = '-id';

$cmp = function ($a, $b) use ($sort) {
    return ($sort == 'id')
        ? ($a < $b) : $a > $b;
};

$events = $events->order_by($sort);
$eventCount = count($events);
$events = new IteratorIterator($events->getIterator());
$events->rewind();
$event = $events->current();
$htmlId = $options['html-id'] ?: ('thread-'.$this->getId());

$thread_attachments = array();
foreach (Attachment::objects()->filter(array(
    'thread_entry__thread__id' => $this->getId(),
))->select_related('thread_entry', 'file') as $att) {
    $thread_attachments[$att->object_id][] = $att;
}

$tid = $this->getObJectId();
if ($this->getObjectType() == 'T')
    $ticket = Ticket::lookup($tid);
?>
<div id="<?php echo $htmlId; ?>">
    <div id="thread-items" data-thread-id="<?php echo $this->getId(); ?>">
    <?php
    if ($entries->exists(true)) {
        $buckets = ThreadEntry::sortEntries($entries, $ticket);
        // TODO: Consider adding a date boundary to indicate significant
        //       changes in dates between thread items.
        foreach ($buckets as $entry) {
            $entry = ThreadEntry::lookup($entry->id);
            $extra = $entry->getMergeData();
            if ($entry->hasFlag(ThreadEntry::FLAG_CHILD) && $extra) {
                if (!is_array($extra))
                    $extra = json_decode($extra, true);
                if (!$thread = Thread::objects()->filter(array('id'=>$extra['thread']))->values_flat('extra'))
                    continue;
                foreach ($thread as $t)
                    $threadExtra = $t[0];
                $threadExtra = json_decode($threadExtra, true);
                $number = $threadExtra['number'];
            } else
                $number = null;

            // Emit all events prior to this entry
            while ($event && $cmp($event->timestamp, $entry->created)) {
                $event->render(ThreadEvent::MODE_STAFF);
                $events->next();
                $event = $events->current();
            }
            ?><div id="thread-entry-<?php echo $entry->getId(); ?>"><?php
            include STAFFINC_DIR . 'templates/thread-entry.tmpl.php';
            ?></div><?php
        }
    }

    // Emit all other events
    while ($event) {
        $event->render(ThreadEvent::MODE_STAFF);
        $events->next();
        $event = $events->current();
    }
    // This should never happen
    if (count($entries) + $eventCount == 0) {
        echo '<p><em>'.__('No entries have been posted to this thread.').'</em></p>';
    }
    ?>
    </div>
</div>
<script type="text/javascript">
    $(function() {
        var container = '<?php echo $htmlId; ?>';

        // Set inline image urls.
        <?php
        $urls = array();
        foreach ($thread_attachments as $eid=>$atts) {
            foreach ($atts as $A) {
                if (!$A->inline)
                    continue;
                $urls[strtolower($A->file->getKey())] = array(
                    'download_url' => $A->file->getDownloadUrl(['id' =>
                        $A->getId()]),
                    'filename' => $A->getFilename(),
                );
            }
        }
        ?>
        $('#'+container).data('imageUrls', <?php echo JsonDataEncoder::encode($urls); ?>);
        // Trigger thread processing.
        if ($.thread)
            $.thread.onLoad(container,
                    {autoScroll: <?php echo $sort == 'id' ? 'true' : 'false'; ?>});

        // Long conversations: older messages fold to one line (click the header to open them),
        // the newest two and the one linked in the address (#entry-N) stay open.
        (function () {
            var $items = $('#' + container + ' #thread-items');
            var $entries = $items.children('div[id^="thread-entry-"]');
            if ($entries.length < 4) return;
            var newest = <?php echo $sort == 'id' ? 'true' : 'false'; ?>;
            var keep = newest ? $entries.slice(-2) : $entries.slice(0, 2);
            var linked = (location.hash.match(/^#entry-(\d+)$/) || [])[1];
            var L = {collapse: <?php echo JsonDataEncoder::encode(__('Collapse all')); ?>,
                     expand: <?php echo JsonDataEncoder::encode(__('Expand all')); ?>,
                     open: <?php echo JsonDataEncoder::encode(__('Show or hide this message')); ?>};
            $entries.each(function () {
                var $e = $(this).children('.thread-entry'), $h = $e.children('.header');
                if (!$h.length) return;
                $h.attr({title: L.open, 'data-fold': ''}).prepend('<i class="icon-chevron-down entry-fold" aria-hidden="true"></i>');
                var text = $.trim($e.find('.thread-body').first().text()).replace(/\s+/g, ' ');
                $h.append($('<span class="entry-snippet"></span>').text(text.length > 140 ? text.slice(0, 140) + '…' : text));
                var open = keep.is(this) || (linked && $(this).find('a[name="entry-' + linked + '"]').length);
                if (!open) $e.addClass('folded');
            });
            $items.parent().prepend('<div class="thread-fold-bar"><a href="#" data-fold-all="1">' + L.collapse
                + '</a> · <a href="#" data-fold-all="0">' + L.expand + '</a></div>');
            $('#' + container).off('click.fold').on('click.fold', '.thread-entry > .header', function (ev) {
                if ($(ev.target).closest('a, button, input, select, [data-dropdown], .action-dropdown, .muted-button').length) return;
                $(this).parent().toggleClass('folded');
            }).on('click.fold', '[data-fold-all]', function (ev) {
                ev.preventDefault();
                var fold = $(this).data('fold-all') == 1;
                $items.find('.thread-entry').toggleClass('folded', fold);
            });
        })();
    });
</script>
