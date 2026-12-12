<?php
// "New version available" pop-up, shown to administrators only
if (!is_object($thisstaff) || !$thisstaff->isAdmin()) return;
require_once INCLUDE_DIR.'class.updatecheck.php';
if (!($new = UpdateCheck::available())) return;
$h = function($s) { return Format::htmlchars((string) $s); };
$notes = trim((string) $new['notes']);
if (function_exists('mb_strimwidth') && mb_strlen($notes) > 1500) $notes = mb_substr($notes, 0, 1500).'…';
?>
<dialog id="update-dialog" class="update-dialog" data-tag="<?php echo $h($new['tag']); ?>" aria-labelledby="upd-title">
    <div class="upd-head">
        <h2 id="upd-title"><?php echo __('A new version is available'); ?></h2>
        <button type="button" class="upd-x" data-upd="later" aria-label="<?php echo __('Close'); ?>">&times;</button>
    </div>
    <p class="upd-versions"><?php echo sprintf(__('You have %s. The latest release is %s.'),
        '<strong>'.$h(UpdateCheck::version()).'</strong>', '<strong>'.$h($new['tag']).'</strong>'); ?></p>
    <?php if ($notes !== '') { ?><div class="upd-notes"><?php echo nl2br($h($notes)); ?></div><?php } ?>
    <h3><?php echo __('How to update'); ?></h3>
    <ol class="upd-steps">
        <li><?php echo __('Back up the database and the helpdesk files.'); ?></li>
        <li><?php echo __('Download the release, or pull it with git, onto the server.'); ?></li>
        <li><?php echo __('Run the update script from the project folder:'); ?> <code>sudo ./manual-update.sh</code></li>
        <li><?php echo __('Open the admin panel. If it asks you to upgrade, run the upgrader.'); ?></li>
    </ol>
    <div class="upd-actions">
        <?php if ($new['url'] && preg_match('#^https?://#i', $new['url'])) { ?>
            <a class="upd-primary" href="<?php echo $h($new['url']); ?>" target="_blank" rel="noopener noreferrer"><?php echo __('View release'); ?></a>
        <?php } ?>
        <button type="button" data-upd="later"><?php echo __('Remind me tomorrow'); ?></button>
        <button type="button" data-upd="skip"><?php echo __('Skip this version'); ?></button>
    </div>
</dialog>
<script type="text/javascript">
(function () {
    var d = document.getElementById('update-dialog');
    if (!d || !d.showModal) return;
    var tag = d.dataset.tag, K1 = 'st-upd-skip', K2 = 'st-upd-later';
    try {
        if (localStorage.getItem(K1) === tag) return;
        if (+localStorage.getItem(K2) > Date.now()) return;
    } catch (e) {}
    d.addEventListener('click', function (e) {
        var b = e.target.closest('[data-upd]');
        if (b) {
            try {
                if (b.dataset.upd === 'skip') localStorage.setItem(K1, tag);
                else localStorage.setItem(K2, Date.now() + 864e5);
            } catch (x) {}
            d.close();
        } else if (e.target === d) d.close();
    });
    d.showModal();
})();
</script>
