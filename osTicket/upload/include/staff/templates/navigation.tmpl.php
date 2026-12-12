<?php
if($nav && ($tabs=$nav->getTabs()) && is_array($tabs)){
    // Switch between the Agent Panel and the Admin Panel: a button at the top of the rail, admins only
    global $thisstaff;
    if ($thisstaff && $thisstaff->isAdmin()) {
        $toAdmin = !defined('ADMINPAGE');
        echo sprintf('<li class="nav-switch"><a class="no-pjax" href="%s" title="%s"><i class="%s" aria-hidden="true"></i><span>%s</span></a></li>',
            ROOT_PATH.'scp/'.($toAdmin ? 'admin.php' : 'index.php'),
            Format::htmlchars($toAdmin ? __('Switch to the Admin Panel') : __('Switch to the Agent Panel')),
            $toAdmin ? 'icon-cog' : 'icon-inbox',
            $toAdmin ? __('Admin') : __('Agent'));
    }
    foreach($tabs as $name =>$tab) {
        if ($tab['href'][0] != '/')
            $tab['href'] = ROOT_PATH . 'scp/' . $tab['href'];
        // Icon for the navigation rail (staff-modern.css); unknown tabs get a dot
        static $tabIcons = array(
            'dashboard' => 'icon-dashboard', 'users' => 'icon-group',
            'tasks' => 'icon-tasks', 'tickets' => 'icon-inbox',
            'kbase' => 'icon-book', 'issues' => 'icon-warning-sign', 'apps' => 'icon-th-large',
            'settings' => 'icon-cog', 'manage' => 'icon-wrench',
            'emails' => 'icon-envelope', 'staff' => 'icon-user',
        );
        $tabIcon = $tabIcons[$name] ?? 'icon-circle';
        echo sprintf('<li class="%s %s" data-tab="%s"><a href="%s" title="%s"><i class="%s" aria-hidden="true"></i><span>%s</span></a></li>',
            isset($tab['active']) ? 'active':'inactive',
            @$tab['class'] ?: '', Format::htmlchars($name),
            $tab['href'], Format::htmlchars($tab['title'] ?? $tab['desc']),
            $tabIcon, $tab['desc']);
        // The tab's sub-menu lives in the rail too: clicking the tab swaps the rail's
        // contents for these entries (see the script below), the back arrow restores it.
        if (($subnav = $nav->getSubMenu($name)) && is_array($subnav)) {
            require_once STAFFINC_DIR.'templates/subnav-icons.php';
            $dn = Format::htmlchars($name);
            echo sprintf('<li class="rail-back" data-for="%s"><a href="#" data-rail-back title="%s"><i aria-hidden="true"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M15 6l-6 6 6 6"/></svg></i><span>%s</span></a></li>',
                $dn, __('Back to main menu'), Format::htmlchars($tab['desc']));
            foreach ($subnav as $k => $item) {
                if (!is_array($item) || isset($item['droponly'])) continue;
                if ($item['href'][0] != '/')
                    $item['href'] = ROOT_PATH . 'scp/' . $item['href'];
                $cur = (isset($tab['active']) && $nav->getActiveMenu() == $k + 1) ? ' current server' : '';
                echo sprintf('<li class="rail-sub%s" data-for="%s"><a href="%s" title="%s"><i aria-hidden="true">%s</i><span>%s</span></a></li>',
                    $cur, $dn, $item['href'], Format::htmlchars($item['title'] ?? ''), st_sub_icon($item['desc']), $item['desc']);
            }
        }

    }
    // Add custom asset upload link for admins, only on admin panel
    global $thisstaff;
    if (defined('ADMINPAGE') && $thisstaff && $thisstaff->isAdmin()) {
        echo '<li class="inactive"><a href="' . ROOT_PATH . 'scp/admin-upload.php" target="_blank" title="Custom Asset Upload"><i class="icon-upload" aria-hidden="true"></i><span>Assets</span></a></li>';
    }

    // Account menu at the bottom of the navigation rail (staff-modern.css)
    global $ost;
    if ($thisstaff && is_object($ost)) {
        $acctName = trim($thisstaff->getName() ?: $thisstaff->getFirstName());
        $acctInitial = Format::htmlchars(mb_strtoupper(mb_substr($acctName, 0, 1)) ?: '?');
        ?>
<li class="nav-user">
  <button type="button" class="nav-user-btn" aria-haspopup="true" aria-expanded="false"
    title="<?php echo Format::htmlchars($acctName); ?>">
    <span class="nav-avatar" aria-hidden="true"><?php echo $acctInitial; ?></span>
    <span><?php echo Format::htmlchars($thisstaff->getFirstName()); ?></span>
  </button>
  <div class="nav-user-menu" role="menu">
    <div class="nav-user-who"><?php echo Format::htmlchars($acctName); ?></div>
    <div class="nav-theme" role="group" aria-label="<?php echo __('Theme'); ?>">
      <button type="button" data-theme-set="light" title="<?php echo __('Light'); ?>" aria-label="<?php echo __('Light'); ?>"><i class="icon-sun" aria-hidden="true"></i></button>
      <button type="button" data-theme-set="dark" title="<?php echo __('Dark'); ?>" aria-label="<?php echo __('Dark'); ?>"><i class="icon-moon" aria-hidden="true"></i></button>
      <button type="button" data-theme-set="system" title="<?php echo __('System'); ?>" aria-label="<?php echo __('System'); ?>"><i class="icon-desktop" aria-hidden="true"></i></button>
    </div>
    <a role="menuitem" href="<?php echo ROOT_PATH; ?>scp/profile.php"><i class="icon-user" aria-hidden="true"></i> <?php echo __('Profile'); ?></a>
    <a role="menuitem" class="no-pjax" href="<?php echo ROOT_PATH; ?>scp/logout.php?auth=<?php echo $ost->getLinkToken(); ?>"><i class="icon-signout" aria-hidden="true"></i> <?php echo __('Log Out'); ?></a>
  </div>
</li>
<?php
    }
}
?>
<script type="text/javascript">
(function() {
  var rail = document.getElementById('nav');
  function items(name) { return [].filter.call(rail.querySelectorAll('li[data-for]'), function (li) { return li.getAttribute('data-for') === name; }); }
  function setSub(name) {
    [].forEach.call(rail.querySelectorAll('li[data-for]'), function (li) { li.classList.remove('on'); });
    rail.classList.remove('sub-mode');
    try { name ? sessionStorage.setItem('st-rail-sub', name) : sessionStorage.removeItem('st-rail-sub'); } catch (e) {}
    if (!name || !items(name).length) return;
    items(name).forEach(function (li) { li.classList.add('on'); });
    rail.classList.add('sub-mode');
    // mark where we are: same file and, when the entry names a tab (t=...), the same tab
    var here = location.pathname.split('/').pop(), q = new URLSearchParams(location.search), hit = null, best = -1;
    items(name).forEach(function (li) {
      if (li.classList.contains('server')) hit = li;
      if (hit && hit.classList.contains('server')) return;
      if (!li.classList.contains('rail-sub')) return;
      var u = new URL(li.querySelector('a').href, location.href);
      if (u.pathname.split('/').pop() !== here) return;
      // an entry matches when every query parameter it names is the same on this page; the most specific wins
      var score = 0, ok = true;
      u.searchParams.forEach(function (v, k) { if (q.get(k) === v) score++; else ok = false; });
      if (ok && score > best) { best = score; hit = li; }
    });
    items(name).forEach(function (li) { li.classList.remove('current'); });
    if (hit) { hit.classList.add('current'); if (rail.scrollWidth > rail.clientWidth) rail.scrollLeft = hit.offsetLeft - (rail.clientWidth - hit.offsetWidth) / 2; }
  }
  // keep the sub-menu showing across page loads while the user stays in that section
  try {
    var saved = sessionStorage.getItem('st-rail-sub'), act = rail.querySelector('li.active[data-tab]');
    if (saved && act && act.getAttribute('data-tab') === saved) setSub(saved); else if (saved) setSub(null);
  } catch (e) {}
  window.__railSetSub = setSub;
  if (window.__railBound) {} else {
    window.__railBound = true;
    document.addEventListener('click', function (e) {
      var back = e.target.closest('[data-rail-back]');
      if (back) { e.preventDefault(); window.__railSetSub(null); return; }
      var tab = e.target.closest('#nav > li[data-tab] > a');
      if (!tab) return;
      var name = tab.parentNode.getAttribute('data-tab');
      var first = document.querySelector('#nav li.rail-sub[data-for="' + name + '"] > a');
      if (first) {
        e.preventDefault(); e.stopPropagation();
        var home = new URL(tab.href, location.href), here = new URL(location.href);
        // on one of the section's list pages the sub-menu opens in place; from an open ticket, a form or any other
        // page the section opens on its own start page (for Tickets: the ticket list), not on that page's first sub-link
        var onList = home.pathname === here.pathname && !here.searchParams.has('id') && !here.searchParams.get('a');
        if (onList) {
          window.__railSetSub(name);
          var u = new URL(first.href, location.href);
          if (u.pathname !== here.pathname || u.search !== here.search) first.click();
        } else {
          try { sessionStorage.setItem('st-rail-sub', name); } catch (x) {}
          location.href = home.href;
        }
      }
    }, true);
    document.addEventListener('keydown', function (e) { if (e.key === 'Escape' && document.getElementById('nav').classList.contains('sub-mode')) window.__railSetSub(null); });
  }
})();
</script>
<script type="text/javascript">
(function() {
  if (window.__navUserBound) return;
  window.__navUserBound = true;
  $(document).on('click', '.nav-user-btn', function(e) {
    e.stopPropagation();
    var $li = $(this).closest('.nav-user'), open = !$li.hasClass('open');
    $li.toggleClass('open', open);
    $(this).attr('aria-expanded', open ? 'true' : 'false');
  });
  $(document).on('click', '.nav-theme button', function(e) {
    e.stopPropagation();
    if (window.stSetTheme) stSetTheme($(this).data('theme-set'));
  });
  $(document).on('click keydown', function(e) {
    if (e.type === 'keydown' && e.key !== 'Escape') return;
    $('.nav-user.open').removeClass('open').find('.nav-user-btn').attr('aria-expanded', 'false');
  });
  // On phones the tab row scrolls sideways: bring the current tab into view
  var cur = document.querySelector('#nav > li.active'), row = cur && cur.parentNode;
  if (row && row.scrollWidth > row.clientWidth)
    row.scrollLeft = cur.offsetLeft - (row.clientWidth - cur.offsetWidth) / 2;
})();
</script>
