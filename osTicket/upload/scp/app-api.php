<?php
/*********************************************************************
    app-api.php

    JSON endpoints for the React staff screens (frontend/).

    Unlike api/ (which signs in with an API key), these use the agent's own
    staff session, so what a screen may show is exactly what that agent may
    see in the classic panel. Reading is open to any agent who may see the ticket; posting needs the same permission as the classic page.

        scp/app-api.php?r=queues
        scp/app-api.php?r=ticket&id=1
        POST scp/app-api.php?r=post   {id, kind: reply|note, text, replyTo: all|user|none}
                                      (needs the X-CSRFToken header, same as the classic panel)
        GET  scp/app-api.php?r=counts           ticket counts per view
        GET  scp/app-api.php?r=shell            menu tabs, logo, agent name
        GET  scp/app-api.php?r=strings          the app's texts in the agent's language
        GET  scp/app-api.php?r=options&id=1     statuses and assignable agents/teams for one ticket
        POST scp/app-api.php?r=change {id, field: status|assignee, value}
        POST scp/app-api.php?r=bulk   {ids[], field: status|assignee, value}
        scp/app-api.php?r=tickets&q=text        basic search (e-mail, number or up to 3 keywords)
        scp/app-api.php?r=tickets&queue=1&p=1[&sort=qs-3&dir=0][&filter=...]

    Errors come back as JSON: {"error": "..."} with the HTTP status set.
**********************************************************************/

// an expired session must answer 401 JSON, not redirect to the login page
function staffLoginPage($msg) {
    header('Content-Type: application/json; charset=utf-8');
    http_response_code(401);
    echo json_encode(array('error' => 'auth', 'message' => (string) $msg));
    exit;
}
define('AJAX_REQUEST', 1);

require('staff.inc.php');
require_once(INCLUDE_DIR.'class.ticket.php');
require_once(INCLUDE_DIR.'class.dept.php');
require_once(INCLUDE_DIR.'class.filter.php');
require_once(INCLUDE_DIR.'class.dynamic_forms.php');
require_once(INCLUDE_DIR.'class.note.php');
require_once(INCLUDE_DIR.'class.task.php');
require_once(INCLUDE_DIR.'class.faq.php');
require_once(INCLUDE_DIR.'class.category.php');
require_once(INCLUDE_DIR.'class.canned.php');
require_once(INCLUDE_DIR.'class.report.php');
require_once(INCLUDE_DIR.'class.issue.php');
require_once(INCLUDE_DIR.'class.dashstats.php');
require_once(INCLUDE_DIR.'class.export.php');

function app_json($data, $status = 200) {
    header('Content-Type: application/json; charset=utf-8');
    header('Cache-Control: no-store');
    http_response_code($status);
    echo json_encode($data, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES | JSON_INVALID_UTF8_SUBSTITUTE);
    exit;
}

// rendered cell (HTML from the queue column) as plain text
function app_text($html) {
    return trim(preg_replace('/\s+/', ' ', html_entity_decode(strip_tags((string) $html), ENT_QUOTES, 'UTF-8')));
}

// [queue, [children...]] pairs from getHierarchicalQueues() as a nested list
function app_queue_nodes($pairs) {
    $out = array();
    foreach ($pairs as $pair) {
        list($q, $children) = $pair;
        // one line under the stock queues saying what is in them (queue ids of a standard install)
        $hints = array(
            1 => __('All open tickets'), 3 => __('Waiting for the customer'), 4 => __('Past their due date'),
            5 => __('Assigned to you or your teams'), 6 => __('Assigned to you'),
            7 => __('Assigned to your teams'), 8 => __('Resolved and closed'),
        );
        $out[] = array(
            'id' => (int) $q->getId(),
            'name' => $q->getName(),
            'hint' => (!$q->isPrivate() && isset($hints[$q->getId()])) ? $hints[$q->getId()] : '',
            'private' => (bool) $q->isPrivate(),
            'children' => app_queue_nodes($children),
        );
    }
    return $out;
}

function app_queue_tree($staff) {
    return app_queue_nodes(CustomQueue::getHierarchicalQueues($staff));
}

function app_entry($e) {
    $types = array('M' => 'message', 'R' => 'response', 'N' => 'note');
    $who = $e->getUser() ?: $e->getStaff();
    return array(
        'id' => (int) $e->getId(),
        'type' => $e->isSystem() ? 'system' : (isset($types[$e->type]) ? $types[$e->type] : 'message'),
        'poster' => $who ? (string) $who->getName() : (string) $e->getPoster(),
        'title' => (string) $e->getTitle(),
        'created' => Format::datetime($e->getCreateDate()),
        'edited' => (bool) ($e->flags & ThreadEntry::FLAG_EDITED),
        'attachments' => (int) $e->getNumAttachments(),
        'files' => app_files($e),
        'avatar' => app_avatar($who),
        'ts' => (int) strtotime($e->getCreateDate()),
        // the same sanitised HTML the classic ticket page shows
        'html' => (string) $e->getBody()->toHtml(),
    );
}

// the picture URL of a user, agent or thread event, when avatars are switched on in the settings
function app_avatar($who, $size = 48) {
    global $cfg;
    if (!$who || !$cfg->isAvatarsEnabled())
        return null;
    try {
        $a = $who->getAvatar($size);
        return $a ? (string) $a->getUrl($size) : null;
    } catch (Throwable $e) {
        return null;
    }
}

// the files attached to a thread entry (inline images are already part of the text)
function app_files($e) {
    $out = array();
    foreach ($e->attachments as $a) {
        if ($a->inline) continue;
        $f = $a->file;
        $out[] = array(
            'name' => (string) $a->getFilename(),
            'size' => (int) $f->size,
            'type' => (string) $f->type,
            'url' => (string) $f->getDownloadUrl(array('id' => $a->getId())),
        );
    }
    return $out;
}

// a line such as "Status changed by Admin 12/14/26" between messages
function app_event($ev) {
    $typed = $ev->getTypedEvent();
    $desc = $typed ? (string) $typed->getDescription(ThreadEvent::MODE_STAFF) : '';
    // the classic page shows a profile picture inside the line; the React line is text only
    $desc = preg_replace('#<img\\b[^>]*>#i', '', $desc);
    if (trim(strip_tags($desc)) === '')
        return null;
    return array(
        'id' => -((int) $ev->id),
        'type' => 'event',
        'poster' => '',
        'title' => '',
        'created' => Format::datetime($ev->timestamp),
        'edited' => false,
        'attachments' => 0,
        'files' => array(),
        'avatar' => app_avatar($ev),
        'ts' => (int) strtotime($ev->timestamp),
        'html' => (string) Format::safe_html($desc),
    );
}

// the allowed-types and size limits of Admin Panel > Settings > Tickets, for files an agent attaches
function app_uploads(&$errors) {
    global $cfg;
    $files = array();
    if (empty($_FILES['files']) || !is_array($_FILES['files']['name']))
        return $files;
    $allowed = array_filter(array_map('trim', preg_split('/[\s,]+/', strtolower($cfg->getAllowedFileTypes()))));
    $any = !$allowed || in_array('.*', $allowed) || in_array('*', $allowed);
    $max = (int) $cfg->getMaxFileSize();
    foreach ($_FILES['files']['name'] as $i => $name) {
        $err = $_FILES['files']['error'][$i];
        if ($err == UPLOAD_ERR_NO_FILE) continue;
        $name = Format::sanitize($name);
        $tmp = $_FILES['files']['tmp_name'][$i];
        if ($err || !is_uploaded_file($tmp)) {
            $errors['files'] = sprintf(__('%s: unable to upload'), $name);
            continue;
        }
        $ext = '.' . strtolower(pathinfo($name, PATHINFO_EXTENSION));
        if (!$any && !in_array($ext, $allowed)) {
            $errors['files'] = sprintf(__('%s: file type is not allowed'), $name);
            continue;
        }
        if ($max && $_FILES['files']['size'][$i] > $max) {
            $errors['files'] = sprintf(__('%s is too big'), $name) . ' (' . Format::file_size($max) . ')';
            continue;
        }
        $files[] = array('name' => $name, 'type' => $_FILES['files']['type'][$i], 'data' => file_get_contents($tmp), 'size' => (int) $_FILES['files']['size'][$i]);
    }
    return $files;
}

// the parts of a ticket that status / assignment changes touch
function app_ticket_state($ticket) {
    global $thisstaff;
    $status = $ticket->getStatus();
    $assignee = $ticket->getAssignee();
    $role = $ticket->getRole($thisstaff);
    $key = '';
    // staff_id also means "closed by" on a closed ticket, so ask getAssignee() instead of the raw ids
    if ($assignee instanceof Staff) $key = 'staff:' . $assignee->getId();
    elseif ($assignee instanceof Team) $key = 'team:' . $assignee->getId();
    return array(
        'status' => $status ? (string) $status->getName() : null,
        'statusId' => $status ? (int) $status->getId() : null,
        'state' => $status ? (string) $status->getState() : null,
        'assignee' => $assignee ? (string) $assignee->getName() : null,
        'assigneeKey' => $key,
        'updated' => Format::datetime($ticket->getUpdateDate()),
        'overdue' => (bool) $ticket->isOverdue(),
        'can' => array(
            'reply' => (bool) ($role && $role->hasPerm(Ticket::PERM_REPLY)),
            'note' => true,
            'assign' => (bool) ($role && $role->hasPerm(Ticket::PERM_ASSIGN)),
            'close' => (bool) ($role && $role->hasPerm(Ticket::PERM_CLOSE)),
            'status' => (bool) $role,
            'transfer' => (bool) ($role && $role->hasPerm(Ticket::PERM_TRANSFER)),
            'delete' => (bool) ($role && $role->hasPerm(Ticket::PERM_DELETE)),
            'edit' => (bool) ($role && $role->hasPerm(Ticket::PERM_EDIT)),
        ),
    );
}

function app_find_ticket($id) {
    global $thisstaff;
    $ticket = $id ? Ticket::lookup((int) $id) : null;
    if (!$ticket || !$ticket->checkStaffPerm($thisstaff))
        app_json(array('error' => 'ticket', 'message' => __('Access denied. Contact admin if you believe this is in error')), 404);
    return $ticket;
}

// One status or assignee change on one ticket. Returns null when it worked, or array(http status, message).
function app_apply_change($ticket, $field, $value) {
    global $thisstaff;
    $role = $ticket->getRole($thisstaff);
    $errors = array();
    $denied = array(403, __('Action denied. Contact admin for access'));

    if ($field === 'status') {
        $status = TicketStatus::lookup((int) $value);
        if (!$status || !in_array($status->getState(), array('open', 'closed')))
            return array(422, __('Unknown status'));
        if ($status->getState() === 'closed' && !($role && $role->hasPerm(Ticket::PERM_CLOSE)))
            return $denied;
        if (!$ticket->setStatus($status, '', $errors))
            return array(422, isset($errors['err']) ? $errors['err'] : __('Unable to change the status of the ticket.'));
        return null;
    }
    if ($field === 'assignee') {
        if (!$role || !$role->hasPerm(Ticket::PERM_ASSIGN))
            return $denied;
        $dept = $ticket->getDept();
        if ($value === '')
            return $ticket->unassign() ? null : array(422, __('Unable to unassign the ticket.'));
        list($kind, $aid) = array_pad(explode(':', $value, 2), 2, 0);
        $who = $kind === 'staff' ? Staff::lookup((int) $aid) : ($kind === 'team' ? Team::lookup((int) $aid) : null);
        if (!$who || !$dept || !$dept->canAssign($who))
            return array(422, __('Permission denied'));
        // the same steps the classic page takes; a team replaces an agent and the other way round
        if ($who instanceof Staff) {
            if ($ticket->getTeamId()) $ticket->setTeamId(0);
            $ok = $ticket->assignToStaff($who, '');
        } else {
            if ($ticket->getStaffId() && !$ticket->isClosed()) $ticket->setStaffId(0);
            $ok = $ticket->assignToTeam($who, '');
        }
        return $ok ? null : array(422, __('Unable to assign the ticket.'));
    }
    return array(400, 'field must be status or assignee');
}

function app_body() {
    // a form with files sends its fields as one JSON string in "payload"; everything else is plain JSON
    $raw = isset($_POST['payload']) ? $_POST['payload'] : file_get_contents('php://input');
    $in = json_decode($raw, true);
    return is_array($in) ? $in : array();
}

$route = isset($_GET['r']) ? $_GET['r'] : '';

// ---- advanced search: the dialog's choices become queue criteria, as the classic advanced search stores them
function app_search_choices() {
    global $thisstaff, $cfg;
    $statuses = array();
    foreach (TicketStatusList::getStatuses(array('states' => array('open', 'closed'))) as $st)
        $statuses[] = array('id' => (string) $st->getId(), 'name' => (string) $st->getName());
    $depts = array();
    foreach (Dept::getDepartments(array('activeonly' => true)) as $id => $name) $depts[] = array('id' => (string) $id, 'name' => (string) $name);
    $topics = array();
    foreach (Topic::getHelpTopics(false, false) as $id => $name) $topics[] = array('id' => (string) $id, 'name' => (string) $name);
    $prios = array();
    foreach (Priority::getPriorities() as $id => $name) $prios[] = array('id' => (string) $id, 'name' => (string) $name);
    $sources = array();
    foreach (Ticket::getSources() as $k => $v) $sources[] = array('id' => (string) $k, 'name' => (string) $v);
    $agents = array();
    foreach (Staff::getStaffMembers(array('available' => true, 'staff' => $thisstaff)) as $id => $name) $agents[] = array('id' => (string) $id, 'name' => (string) $name);
    $teams = array();
    foreach (Team::getActiveTeams() as $id => $name) $teams[] = array('id' => (string) $id, 'name' => (string) $name);
    $periods = array();
    foreach (DatetimeField::periods() as $k => $v) $periods[] = array('id' => (string) $k, 'name' => (string) $v);
    return array('statuses' => $statuses, 'depts' => $depts, 'topics' => $topics, 'priorities' => $prios, 'sources' => $sources,
        'agents' => $agents, 'teams' => $teams, 'periods' => $periods);
}

function app_search_criteria($adv) {
    $c = array();
    if (!is_array($adv)) return $c;
    $pick = function ($key, $field, $list) use (&$c, $adv) {
        if (empty($adv[$key]) || !is_array($adv[$key])) return;
        $names = array();
        foreach ($list as $o) $names[$o['id']] = $o['name'];
        $v = array();
        foreach ($adv[$key] as $id) if (isset($names[(string) $id])) $v[(string) $id] = $names[(string) $id];
        if ($v) $c[] = array($field, 'includes', $v);
    };
    $ch = app_search_choices();
    if (!empty($adv['keywords']) && trim((string) $adv['keywords']) !== '')
        $c[] = array(':keywords', null, trim((string) $adv['keywords']));
    if (isset($adv['state']) && in_array($adv['state'], array('open', 'closed'), true))
        $c[] = array('status__state', 'includes', array($adv['state'] => ucfirst($adv['state'])));
    $pick('status', 'status__id', $ch['statuses']);
    $pick('dept', 'dept_id', $ch['depts']);
    $pick('topic', 'topic_id', $ch['topics']);
    $pick('priority', 'priority', $ch['priorities']);
    $pick('source', 'source', $ch['sources']);
    $pick('agent', 'staff_id', $ch['agents']);
    $pick('team', 'team_id', $ch['teams']);
    foreach (array('overdue' => 'isoverdue', 'answered' => 'isanswered', 'assigned' => 'isassigned') as $k => $f)
        if (isset($adv[$k]) && in_array($adv[$k], array('set', 'nset'), true))
            $c[] = array($f, $adv[$k], null);
    $periods = DatetimeField::periods();
    foreach (array('created' => 'created', 'updated' => 'lastupdate', 'closed' => 'closed', 'due' => 'duedate') as $k => $f)
        if (!empty($adv[$k]) && isset($periods[$adv[$k]]))
            $c[] = array($f, 'period', $adv[$k]);
    return $c;
}

if ($route === 'counts') {
    // the numbers next to the views, as in the classic Views panel (osTicket caches them for 5 minutes; fresh=1 skips that)
    app_json(array('counts' => (object) Format::number(SavedQueue::counts($thisstaff, empty($_GET['fresh']), array()))));
}

if ($route === 'shell') {
    // what the page around the list needs: the agent panel's own menu, the logo and who is logged in
    $langs = array();
    if ($cfg->getSecondaryLanguages())
        foreach (Internationalization::getConfiguredSystemLanguages() as $l)
            // each language in its own words, whichever language the panel is in now
            $langs[] = array('code' => (string) $l['code'], 'name' => (string) (extension_loaded('intl') ? Locale::getDisplayName($l['code'], $l['code']) : (isset($l['nativeName']) ? $l['nativeName'] : $l['code'])));
    $nav = new StaffNav($thisstaff);
    $tabs = array();
    foreach ($nav->getTabs() as $id => $tab)
        $tabs[] = array('id' => $id, 'name' => (string) $tab['desc'], 'title' => (string) $tab['title'], 'href' => $tab['href'], 'active' => $id === 'tickets');
    $dark = $cfg->getStaffDarkLogoId();
    app_json(array(
        'nav' => $tabs,
        'logo' => ROOT_PATH . 'scp/logo.php?' . strtotime($cfg->lastModified('staff_logo_id')),
        'logoDark' => $dark ? ROOT_PATH . 'scp/logo.php?dark&' . strtotime($cfg->lastModified('staff_dark_logo_id')) : '',
        'langs' => count($langs) > 1 ? $langs : array(),
        'lang' => (string) Internationalization::getCurrentLanguage($thisstaff),
        'name' => (string) $thisstaff->getName(),
        'firstName' => (string) $thisstaff->getFirstName(),
        'admin' => (bool) $thisstaff->isAdmin(),
        'audit' => $thisstaff->isAdmin() && PluginManager::auditPlugin() ? true : false,
        'force' => (bool) ($thisstaff->forcePasswdChange() || $thisstaff->force2faConfig()),
        'logout' => ROOT_PATH . 'scp/logout.php?auth=' . $ost->getLinkToken(),
        'canCreate' => (bool) $thisstaff->hasPerm(Ticket::PERM_CREATE, false),
        'kbManage' => app_kb_manage(),
        'kbCanned' => app_canned_allowed(),
        'csrf' => $ost->getCSRFToken(),
    ));
}

if ($route === 'langset') {
    // the language switcher in the user menu: only the languages the system offers
    if ($_SERVER['REQUEST_METHOD'] !== 'POST')
        app_json(array('error' => 'method', 'message' => 'POST required'), 405);
    $in = app_body();
    $code = isset($in['lang']) ? (string) $in['lang'] : '';
    $ok = array_keys((array) Internationalization::getConfiguredSystemLanguages());
    if (!in_array($code, $ok, true))
        app_json(array('error' => 'invalid', 'message' => __('Unknown language')), 422);
    $staff = Staff::lookup($thisstaff->getId());
    $staff->lang = $code;
    $staff->save();
    $_SESSION['::lang'] = null;
    app_json(array('ok' => true));
}

if ($route === 'queues') {
    $saved = array();
    foreach (SavedSearch::forStaff($thisstaff)->filter(array('staff_id' => $thisstaff->getId()))->order_by('title') as $q)
        $saved[] = array('id' => (int) $q->getId(), 'name' => (string) $q->getName());
    app_json(array('queues' => app_queue_tree($thisstaff), 'saved' => $saved));
}

if ($route === 'export') {
    // CSV of the list on screen, with the queue's own export columns (as the classic export did)
    $searchText = '';
    $advSearch = false;
    $queue = app_resolve_queue($searchText, $advSearch);
    if (!$queue->checkAccess($thisstaff))
        app_json(array('error' => 'denied', 'message' => __('Access denied')), 403);
    $name = $searchText !== '' ? __('Search') : ($advSearch ? __('Advanced Search') : $queue->getName());
    $exporter = new CsvExporter(array('filename' => sprintf('%s Tickets-%s.csv', $name, date('Ymd')), 'interval' => 5));
    // done in this request: the file is built, then handed to the browser (the classic export ran in the background and was polled)
    @set_time_limit(0);
    $queue->export($exporter);
    $exporter->download();
    exit;
}

if ($route === 'print' || $route === 'zip') {
    $ticket = app_find_ticket(isset($_GET['id']) ? $_GET['id'] : 0);
    if ($route === 'print') {
        if (!extension_loaded('mbstring'))
            app_json(array('error' => 'failed', 'message' => sprintf('%s %s', 'mbstring', __('extension required to print ticket to PDF'))), 500);
        if (!$ticket->pdfExport(isset($_GET['psize']) ? $_GET['psize'] : null, !empty($_GET['notes']), !empty($_GET['events'])))
            app_json(array('error' => 'failed', 'message' => __('Unable to export the ticket to PDF for print.')), 500);
        exit;
    }
    if (!$ticket->zipExport(!empty($_GET['notes']), !empty($_GET['tasks'])))
        app_json(array('error' => 'failed', 'message' => __('Unable to export the ticket to ZIP.')), 500);
    exit;
}

if ($route === 'searchopts') {
    app_json(app_search_choices());
}

if ($route === 'savesearch') {
    if ($_SERVER['REQUEST_METHOD'] !== 'POST')
        app_json(array('error' => 'method', 'message' => 'POST required'), 405);
    $in = app_body();
    $name = trim((string) (isset($in['name']) ? $in['name'] : ''));
    $criteria = app_search_criteria(isset($in['adv']) ? $in['adv'] : null);
    if ($name === '')
        app_json(array('error' => 'invalid', 'message' => __('A title is required')), 422);
    if (!$criteria)
        app_json(array('error' => 'invalid', 'message' => __('No criteria specified')), 422);
    if (SavedSearch::lookup(array('title' => Format::htmlchars($name), 'parent_id' => 0, 'staff_id' => $thisstaff->getId())))
        app_json(array('error' => 'invalid', 'message' => __('Saved queue with same name exists')), 422);
    $q = SavedSearch::create(array('root' => 'T', 'staff_id' => $thisstaff->getId(), 'title' => Format::htmlchars($name), 'parent_id' => 0,
        'flags' => SavedQueue::FLAG_INHERIT_COLUMNS, 'path' => '', 'sort' => 0));
    $q->config = JsonDataEncoder::encode(array('criteria' => $criteria, 'conditions' => array()));
    if (!$q->save(true))
        app_json(array('error' => 'invalid', 'message' => sprintf(__('Unable to create %s.'), __('saved search'))), 500);
    $q->path = (string) $q->getId();
    $q->save();
    app_json(array('ok' => true, 'id' => (int) $q->getId()));
}

if ($route === 'delsearch') {
    if ($_SERVER['REQUEST_METHOD'] !== 'POST')
        app_json(array('error' => 'method', 'message' => 'POST required'), 405);
    $in = app_body();
    $q = SavedSearch::lookup((int) (isset($in['id']) ? $in['id'] : 0));
    if (!$q || $q->staff_id != $thisstaff->getId() || $q->isAQueue())
        app_json(array('error' => 'invalid', 'message' => __('No such saved search')), 404);
    if (!$q->delete())
        app_json(array('error' => 'invalid', 'message' => __('Unable to delete')), 500);
    app_json(array('ok' => true));
}

// the list a request asks for: a search ("q"), an advanced search ("adv") or a queue, else the default queue
function app_resolve_queue(&$searchText = '', &$advSearch = false) {
    global $cfg, $thisstaff;
    $queue = null;
    $searchText = isset($_GET['q']) ? trim((string) $_GET['q']) : '';
    if ($searchText !== '') {
        // the classic basic search: an e-mail address, a ticket number or keywords (at most 4 words)
        if (mb_str_wc($searchText) >= 4)
            app_json(array('error' => 'invalid', 'message' => sprintf(__('Search term cannot have more than %d keywords'), 4)), 422);
        if (Validator::is_emailish($searchText))
            $criteria = array('user__emails__address', Validator::is_valid_email($searchText) ? 'equal' : 'contains', $searchText);
        elseif (Validator::is_numeric($searchText))
            $criteria = array('number', 'contains', $searchText);
        else
            $criteria = array(':keywords', null, $searchText);
        $key = substr(md5($searchText), -10);
        $_SESSION['advsearch'][$key] = array($criteria);
        $queue = AdhocSearch::load($key);
    }
    elseif (isset($_GET['adv']) && $_GET['adv'] !== '') {
        $criteria = app_search_criteria(json_decode((string) $_GET['adv'], true));
        if (!$criteria)
            app_json(array('error' => 'invalid', 'message' => __('No criteria specified')), 422);
        $key = substr(md5(json_encode($criteria)), -10);
        $_SESSION['advsearch'][$key] = $criteria;
        $queue = AdhocSearch::load($key);
        $advSearch = true;
    }
    elseif (isset($_GET['queue']) && (int) $_GET['queue'])
        $queue = SavedQueue::lookup((int) $_GET['queue']);
    if (!$queue && ($qid = $cfg->getDefaultTicketQueueId()))
        $queue = SavedQueue::lookup($qid);
    if (!$queue) {
        $tree = CustomQueue::getHierarchicalQueues($thisstaff);
        if ($tree) list($queue,) = $tree[0];
    }
    if (!$queue)
        app_json(array('error' => 'queue', 'message' => 'No queue'), 404);
    return $queue;
}

if ($route === 'tickets') {
    $searchText = '';
    $advSearch = false;
    $queue = app_resolve_queue($searchText, $advSearch);

    $quick = isset($_GET['filter']) ? $_GET['filter'] : null;
    $tickets = $queue->getQuery(false, $quick);

    // same visibility rules as the classic list
    if (!$queue->ignoreVisibilityConstraints($thisstaff) || $queue->isAQueue() || $queue->isASubQueue())
        $tickets->filter($thisstaff->getTicketsVisibility());
    if ($queue->isAQueue() || $queue->isASubQueue())
        $tickets->filter(Q::any(array('ticket_pid' => null, 'flags__hasbit' => TICKET::FLAG_LINKED)));

    TicketForm::ensureDynamicDataView();
    $columns = $queue->getColumns();

    // sorting: a queue sort ("qs-N") or the queue's default
    $dir = isset($_GET['dir']) ? (int) $_GET['dir'] : 0;
    $sortApplied = false;
    if (isset($_GET['sort']) && strpos($_GET['sort'], 'qs-') === 0
            && ($qs = QueueSort::lookup((int) substr($_GET['sort'], 3)))) {
        $qs->applySort($tickets, $dir);
        $sortApplied = true;
    } elseif (($qs = $queue->getDefaultSort())) {
        $qs->applySort($tickets, $dir);
        $sortApplied = true;
    }
    if (!$sortApplied)
        $tickets->order_by('-created');

    $page = isset($_GET['p']) && is_numeric($_GET['p']) ? max(1, (int) $_GET['p']) : 1;
    // a tie-breaker, so tickets with the same sort value (no due date) do not move between pages
    $tickets->order_by('-ticket_id');
    // referrals and keyword matches join several rows per ticket: the list, its total and its pages are by ticket
    $tickets->distinct('ticket_id');
    $total = $tickets->count();
    $pageNav = new Pagenate($total, $page, PAGE_LIMIT);
    $tickets = $pageNav->paginateSimple($tickets);
    // pick the page's ids first: the column extras are then worked out for those 50 rows, not for every match
    if (empty($tickets->extra['tables'])) {
        $ids = clone $tickets;
        $ids->annotations = array();
        $ids->related = false;
        $found = array();
        foreach ($ids->values_flat('ticket_id') as $r)
            $found[] = $r[0];
        $tickets->filter(array('ticket_id__in' => $found ?: array(0)));
        $tickets->limit = false;
        $tickets->offset = false;
    }

    $cols = array();
    foreach ($columns as $C)
        $cols[] = array(
            'id' => (int) $C->id,
            'heading' => $C->getLocalHeading(),
            'kind' => preg_replace('/[^a-z0-9]+/', '-', strtolower((string) $C->primary)),
        );

    $rows = array();
    foreach ($tickets as $T) {
        $cells = array();
        foreach ($columns as $C) {
            list($contents,) = $C->render($T);
            $cells[] = app_text($contents);
        }
        $rows[] = array(
            'id' => (int) $T['ticket_id'],
            'number' => (string) $T['number'],
            'subject' => (string) $T['cdata__subject'],
            'source' => strtolower((string) $T['source']),
            'overdue' => (bool) $T['isoverdue'],
            'threads' => (int) $T['_thread_count'],
            'attachments' => (int) $T['_att_count'],
            'locked' => (bool) $T['_locked'],
            'cells' => $cells,
        );
    }

    $sorts = array();
    foreach ($queue->getSortOptions() as $s)
        $sorts[] = array('id' => 'qs-'.$s->id, 'name' => $s->getName());

    app_json(array(
        'queue' => array('id' => ($searchText !== '' || $advSearch) ? 0 : (int) $queue->getId(), 'name' => $searchText !== '' ? sprintf(__('Search: %s'), $searchText) : ($advSearch ? __('Advanced Search') : $queue->getName())),
        'total' => (int) $total,
        'page' => (int) $page,
        'pageSize' => (int) PAGE_LIMIT,
        'columns' => $cols,
        'rows' => $rows,
        'sorts' => $sorts,
        'canManage' => (bool) $thisstaff->hasPerm(Ticket::PERM_CLOSE, false),
    ));
}

if ($route === 'ticket') {
    $ticket = isset($_GET['id']) ? Ticket::lookup((int) $_GET['id']) : null;
    if (!$ticket || !$ticket->checkStaffPerm($thisstaff))
        app_json(array('error' => 'ticket', 'message' => __('Access denied. Contact admin if you believe this is in error')), 404);

    // the Help Desk Audit plugin records who looked at a ticket
    $viewInfo = array('type' => 'viewed');
    Signal::send('object.view', $ticket, $viewInfo);

    $name = function ($o) { return $o ? (string) $o->getName() : null; };
    $status = $ticket->getStatus();
    $priority = $ticket->getPriority();
    $due = $ticket->getEstDueDate();

    // ticket locks as in the classic panel: opening a ticket takes the lock (mode "on view"), someone else's lock is shown
    $lockInfo = null;
    if ($cfg->isTicketLockEnabled()) {
        $lock = $ticket->getLock();
        if (!$lock && $cfg->getTicketLockMode() == Lock::MODE_ON_VIEW)
            $lock = $ticket->acquireLock($thisstaff->getId());
        if ($lock)
            $lockInfo = array('mine' => $lock->getStaffId() == $thisstaff->getId(), 'by' => (string) $lock->getStaffName(), 'seconds' => (int) $lock->getTime());
    }

    $thread = array();
    if (($t = $ticket->getThread())) {
        $entries = $t->getEntries()->order_by('id');
        foreach ($entries as $e)
            $thread[] = app_entry(ThreadEntry::lookup($e->id));
        // status, assignment and similar events sit between the messages, as in the classic page
        foreach ($t->getEvents() as $ev)
            if (($line = app_event($ev)))
                $thread[] = $line;
        usort($thread, function ($a, $b) {
            if ($a['ts'] !== $b['ts'])
                return $a['ts'] - $b['ts'];
            // same second: the event goes first, as it happened to cause the message
            $ea = $a['type'] === 'event' ? 0 : 1;
            $eb = $b['type'] === 'event' ? 0 : 1;
            return $ea !== $eb ? $ea - $eb : abs($a['id']) - abs($b['id']);
        });
    }

    app_json(array(
        'id' => (int) $ticket->getId(),
        'number' => (string) $ticket->getNumber(),
        'subject' => (string) $ticket->getSubject(),
        'priority' => $priority ? (string) (method_exists($priority, 'getDesc') ? $priority->getDesc() : $priority) : null,
        'department' => $name($ticket->getDept()),
        'helpTopic' => $ticket->getHelpTopic() ? (string) $ticket->getHelpTopic() : null,
        'source' => (string) $ticket->getSource(),
        'requester' => array('name' => $name($ticket->getOwner()), 'email' => (string) $ticket->getEmail()),
        'created' => Format::datetime($ticket->getCreateDate()),
        'answered' => (bool) $ticket->isAnswered(),
        'due' => $due ? Format::datetime($due) : null,
        'answered' => (bool) $ticket->isAnswered(),
        'thread' => $thread,
        'lock' => $lockInfo,
        'audit' => $thisstaff->isAdmin() && PluginManager::auditPlugin() ? true : false,
        'csrf' => $ost->getCSRFToken(),
    ) + app_ticket_state($ticket));
}

if ($route === 'strings') {
    // scp/app/strings.json is written at build time: every text the React code passes to t()
    $keys = json_decode((string) @file_get_contents(__DIR__ . '/app/strings.json'), true);
    $out = array();
    foreach ((is_array($keys) ? $keys : array()) as $k)
        $out[$k] = __($k);
    app_json(array('strings' => (object) $out));
}

if ($route === 'options') {
    // with an id: what that ticket allows. Without: the lists for a bulk change (each ticket is checked when applied)
    $ticket = !empty($_GET['id']) ? app_find_ticket($_GET['id']) : null;
    $statuses = array();
    foreach (TicketStatusList::getStatuses(array('states' => array('open', 'closed'))) as $st)
        $statuses[] = array('id' => (int) $st->getId(), 'name' => (string) $st->getName(), 'state' => (string) $st->getState());

    $dept = $ticket ? $ticket->getDept() : null;
    $agents = array();
    $teams = array();
    $role = $ticket ? $ticket->getRole($thisstaff) : null;
    if ((!$ticket && $thisstaff->hasPerm(Ticket::PERM_ASSIGN, false)) || ($role && $role->hasPerm(Ticket::PERM_ASSIGN) && $dept)) {
        foreach ($thisstaff->getDeptAgents(array('available' => true)) as $a)
            if (!$dept || $dept->canAssign($a))
                $agents[(int) $a->getId()] = array('key' => 'staff:' . $a->getId(), 'name' => (string) $a->getName());
        foreach (Team::getActiveTeams() as $tid => $tname)
            if (!$dept || (($tm = Team::lookup($tid)) && $dept->canAssign($tm)))
                $teams[] = array('key' => 'team:' . $tid, 'name' => (string) $tname);
    }
    app_json(array('statuses' => $statuses, 'agents' => array_values($agents), 'teams' => $teams));
}

if ($route === 'change') {
    if ($_SERVER['REQUEST_METHOD'] !== 'POST')
        app_json(array('error' => 'method', 'message' => 'POST required'), 405);
    $in = app_body();
    $ticket = app_find_ticket(isset($in['id']) ? $in['id'] : 0);
    $err = app_apply_change($ticket, isset($in['field']) ? $in['field'] : '', isset($in['value']) ? (string) $in['value'] : '');
    if ($err)
        app_json(array('error' => 'invalid', 'message' => $err[1]), $err[0]);
    $ticket = Ticket::lookup($ticket->getId());
    app_json(array('ok' => true) + app_ticket_state($ticket));
}

if ($route === 'bulk') {
    // the same change for several tickets; each one is checked on its own and reported if it fails
    if ($_SERVER['REQUEST_METHOD'] !== 'POST')
        app_json(array('error' => 'method', 'message' => 'POST required'), 405);
    $in = app_body();
    $ids = array_slice(array_unique(array_filter(array_map('intval', (array) (isset($in['ids']) ? $in['ids'] : array())))), 0, 200);
    $field = isset($in['field']) ? $in['field'] : '';
    $value = isset($in['value']) ? (string) $in['value'] : '';
    if (!$ids || !in_array($field, array('status', 'assignee'), true))
        app_json(array('error' => 'invalid', 'message' => 'ids and field are required'), 400);
    $done = 0;
    $failed = array();
    foreach ($ids as $id) {
        $ticket = Ticket::lookup($id);
        if (!$ticket || !$ticket->checkStaffPerm($thisstaff)) {
            $failed[] = array('id' => $id, 'number' => '', 'message' => __('Access denied. Contact admin if you believe this is in error'));
            continue;
        }
        if (($err = app_apply_change($ticket, $field, $value)))
            $failed[] = array('id' => $id, 'number' => (string) $ticket->getNumber(), 'message' => $err[1]);
        else
            $done++;
    }
    app_json(array('ok' => !$failed, 'done' => $done, 'failed' => $failed));
}

// ---- ticket fields: the built-in ones (priority, help topic, SLA, source, due date) and the custom form fields
function app_field_kind($f) {
    if ($f instanceof BooleanField) return 'bool';
    if ($f instanceof TextareaField) return 'memo';
    if ($f instanceof DatetimeField) return 'date';
    if ($f instanceof FileUploadField || $f instanceof ThreadEntryField) return 'file';
    if ($f instanceof ChoiceField) return 'choice';
    if (get_class($f) === 'TextboxField' || $f instanceof PhoneField) return 'text';
    return 'other';
}

function app_field_info($ticket, $f, $key, $answer = null) {
    global $thisstaff;
    $kind = app_field_kind($f);
    // a ticket's fields follow the agent's role in the ticket's department; other owners (a user) follow the directory permission
    $role = $ticket ? $ticket->getRole($thisstaff) : null;
    $mayEdit = $ticket ? (bool) ($role && $role->hasPerm(Ticket::PERM_EDIT)) : (bool) $thisstaff->hasPerm(User::PERM_EDIT);
    $choices = array();
    $multi = false;
    if ($kind === 'choice') {
        foreach ((array) $f->getChoices() as $k => $v)
            $choices[] = array('key' => (string) $k, 'name' => (string) $v);
        $cfg_ = $f->getConfiguration();
        $multi = !empty($cfg_['multiselect']);
    }
    // current value as the editor needs it, and as text for the page
    $value = $answer ? $answer->getValue() : $f->get('default');
    $raw = null;
    $display = '';
    if ($kind === 'bool') {
        $raw = (bool) $value;
        $display = $raw ? __('Yes') : __('No');
    }
    elseif ($kind === 'choice') {
        $keys = array();
        if (is_array($value)) $keys = array_map('strval', array_keys($value));
        elseif (is_object($value) && method_exists($value, 'getId')) $keys = array((string) $value->getId());
        elseif ($value !== null && $value !== '') $keys = array((string) $value);
        $names = array();
        foreach ($choices as $c)
            if (in_array($c['key'], $keys, true)) $names[] = $c['name'];
        $raw = $multi ? $keys : ($keys ? $keys[0] : '');
        $display = $answer ? trim(strip_tags((string) $answer->display())) : implode(', ', $names);
        if ($display === '' && $names) $display = implode(', ', $names);
    }
    elseif ($kind === 'date') {
        $ts = is_numeric($value) ? (int) $value : ($value ? strtotime((string) $value) : 0);
        $raw = $ts ? date('Y-m-d H:i', $ts) : '';
        $display = $answer ? trim(strip_tags((string) $answer->display())) : ($ts ? Format::datetime($ts) : '');
        if ($f->get('name') === 'duedate')
            $raw = $ts ? Format::date($ts, false, 'yyyy-MM-dd HH:mm', null) : '';
    }
    elseif ($kind === 'file' || $kind === 'other') {
        $display = $answer ? trim(strip_tags((string) $answer->display())) : '';
    }
    else {
        $raw = is_scalar($value) ? (string) $value : '';
        $display = $answer ? trim(strip_tags((string) $answer->display())) : $raw;
        if ($kind === 'memo') $raw = trim(strip_tags(str_replace(array('<br>', '<br/>', '</p>'), "\n", (string) $raw)));
    }
    return array(
        'key' => (string) $key,
        'label' => (string) ($answer ? $answer->getLocal('label') : $f->getLabel()),
        'kind' => $kind,
        'multi' => $multi,
        'choices' => $choices,
        'value' => $raw,
        'display' => $display,
        'required' => (bool) ($answer && method_exists($f, 'isRequiredForStaff') ? $f->isRequiredForStaff() : $f->get('required')),
        'editable' => (bool) ($mayEdit && (!method_exists($f, 'isEditableToStaff') || $f->isEditableToStaff()) && !in_array($kind, array('file', 'other'), true)),
    );
}

if ($route === 'fields') {
    $ticket = app_find_ticket(isset($_GET['id']) ? $_GET['id'] : 0);
    $core = array();
    foreach (array('topic', 'sla', 'source', 'duedate') as $fid)
        if (($f = $ticket->getField($fid)))
            $core[] = app_field_info($ticket, $f, $fid);
    $forms = array();
    foreach (DynamicFormEntry::forTicket($ticket->getId()) as $form) {
        $form->addMissingFields();
        $disabled = Ticket::getMissingRequiredFields($ticket, true);
        $answers = $form->getAnswers()->exclude(Q::any(array(
            'field__flags__hasbit' => DynamicFormField::FLAG_EXT_STORED,
            'field__name__in' => array('subject', 'priority'),
            'field__id__in' => $disabled,
        )));
        $list = array();
        foreach ($answers as $a) {
            $f = $a->getField();
            if (!$f->isVisibleToStaff()) continue;
            $list[] = app_field_info($ticket, $f, $a->getLocal('id'), $a);
        }
        if ($list)
            $forms[] = array('title' => (string) $form->getTitle(), 'fields' => $list);
    }
    // subject and priority are fields of the ticket form too; the page shows them in its header
    $head = array();
    foreach (array('subject', 'priority') as $name) {
        foreach (DynamicFormEntry::forTicket($ticket->getId()) as $form)
            foreach ($form->getAnswers() as $a)
                if ($a->getField()->get('name') === $name && $a->getField()->isVisibleToStaff()) {
                    $head[] = app_field_info($ticket, $a->getField(), $a->getLocal('id'), $a);
                    break 2;
                }
    }
    app_json(array('head' => $head, 'core' => $core, 'forms' => $forms));
}

if ($route === 'field') {
    // change one field, the same way the classic inline editor does
    if ($_SERVER['REQUEST_METHOD'] !== 'POST')
        app_json(array('error' => 'method', 'message' => 'POST required'), 405);
    $in = app_body();
    $ticket = app_find_ticket(isset($in['id']) ? $in['id'] : 0);
    if (!$ticket->checkStaffPerm($thisstaff, Ticket::PERM_EDIT))
        app_json(array('error' => 'perm', 'message' => __('Permission denied')), 403);
    $fid = isset($in['field']) ? (string) $in['field'] : '';
    if (!($field = $ticket->getField($fid)))
        app_json(array('error' => 'invalid', 'message' => __('No such field')), 404);
    $kind = app_field_kind($field);
    if ($kind === 'file' || $kind === 'other' || ($field->answer && !$field->isEditableToStaff()))
        app_json(array('error' => 'invalid', 'message' => sprintf(__('%s can not be edited'), __($field->getLabel()))), 422);

    if ($kind === 'choice' && $val_ = (isset($in['value']) ? $in['value'] : '')) {
        $known = array_map('strval', array_keys((array) $field->getChoices()));
        foreach ((array) $val_ as $one)
            if ($one !== '' && !in_array((string) $one, $known, true))
                app_json(array('error' => 'invalid', 'message' => __('Invalid selection')), 422);
    }
    $probe = $field->getEditForm();
    $name = $probe->getField('field')->getFormName();
    $cname = $probe->getField('comments')->getFormName();
    $val = isset($in['value']) ? $in['value'] : '';
    $src = array($cname => isset($in['comments']) && trim($in['comments']) !== '' ? '<p>' . nl2br(Format::htmlchars(trim($in['comments']))) . '</p>' : '');
    if ($kind === 'bool')
        $src[$name] = $val ? array($field->get('id')) : array();
    elseif ($kind === 'choice' && $field->get('id') && !is_array($val) && $val === '')
        $src[$name] = '';
    else
        $src[$name] = $val;
    $form = $field->getEditForm($src);
    $errors = array();
    if (!$form->isValid() || !$ticket->updateField($form, $errors)) {
        $form->addErrors($errors);
        $msg = !empty($errors['field']) ? $errors['field'] : __('Unable to update field');
        foreach ($form->errors() as $e) { $msg = is_array($e) ? reset($e) : $e; break; }
        app_json(array('error' => 'invalid', 'message' => (string) $msg), 422);
    }
    app_json(array('ok' => true));
}

// ---- people and relations: requester, collaborators, banned e-mail, overdue flag, merged/linked tickets, tasks
function app_ticket_row($t, $extra = array()) {
    $subject = '';
    if (is_array($t)) { $id = (int) $t[0]; $number = (string) $t[1]; $subject = (string) $t[6]; $user = (string) $t[7]; }
    else { $id = (int) $t->getId(); $number = (string) $t->getNumber(); $subject = (string) $t->getSubject(); $user = ''; }
    return array_merge(array('id' => $id, 'number' => $number, 'subject' => $subject, 'user' => $user), $extra);
}

function app_relations($ticket) {
    global $thisstaff;
    $role = $ticket->getRole($thisstaff);
    $dept = $ticket->getDept();
    $has = function ($p) use ($role) { return (bool) ($role && $role->hasPerm($p)); };

    $collabs = array();
    if (($thread = $ticket->getThread()) && $ticket->getId() == $thread->getObjectId())
        foreach ($thread->getCollaborators() as $c)
            $collabs[] = array('id' => (int) $c->getId(), 'name' => (string) $c->getName(), 'email' => (string) $c->getEmail(), 'active' => (bool) $c->isActive());

    $family = array('type' => $ticket->isMerged() ? $ticket->getMergeType() : null, 'parent' => null, 'children' => array());
    if ($ticket->isChild() && ($p = Ticket::lookup($ticket->getPid())))
        $family['parent'] = app_ticket_row($p, array('type' => $p->getMergeType()));
    if ($ticket->isParent())
        foreach ($ticket->getChildren() as $ch)
            $family['children'][] = app_ticket_row($ch, array('type' => $ticket->getMergeType()));

    $tasks = array();
    foreach ($ticket->tasks as $tm)
        if (($task = Task::lookup($tm->getId())))
            $tasks[] = array('id' => (int) $task->getId(), 'number' => (string) $task->getNumber(), 'title' => (string) $task->getTitle(),
                'open' => (bool) $task->isOpen(), 'assignee' => ($a = $task->getAssigned()) ? (string) $a : null,
                'due' => $task->getDueDate() ? Format::datetime($task->getDueDate()) : null);

    $email = $ticket->getEmail();
    return array(
        'collaborators' => $collabs,
        'family' => $family,
        'tasks' => $tasks,
        'banned' => (bool) ($email && BanList::includes($email)),
        'can' => array(
            'edit' => $has(Ticket::PERM_EDIT),
            'merge' => $has(Ticket::PERM_MERGE),
            'link' => $has(Ticket::PERM_LINK),
            'ban' => (bool) $thisstaff->hasPerm(Email::PERM_BANLIST),
            'overdue' => (bool) ($dept && $dept->isManager($thisstaff)),
            'task' => (bool) $thisstaff->hasPerm(Task::PERM_CREATE, false),
        ),
    );
}

// ---- the task list: queues (open, mine, overdue, closed), search, sort, paging, CSV export
function app_task_stats() {
    global $thisstaff;
    $s = $thisstaff->getTasksStats() ?: array();
    return array('open' => (int) ($s['open'] ?? 0), 'assigned' => (int) ($s['assigned'] ?? 0),
        'overdue' => (int) ($s['overdue'] ?? 0), 'closed' => (int) ($s['closed'] ?? 0));
}

if ($route === 'tasklist') {
    TaskForm::ensureDynamicDataView();
    $queue = isset($_GET['queue']) ? (string) $_GET['queue'] : 'open';
    if (!in_array($queue, array('open', 'assigned', 'overdue', 'closed'), true)) $queue = 'open';
    $q = trim((string) (isset($_GET['q']) ? $_GET['q'] : ''));
    $tasks = Task::objects();
    if ($q !== '') {
        // a search looks at every task the agent may see, as in the classic panel
        $tasks->filter(Q::any(array('number__startswith' => $q, 'cdata__title__contains' => $q)));
        $queue = '';
    } else {
        $open = new Q(array('flags__hasbit' => TaskModel::ISOPEN));
        if ($queue === 'closed') $open->negate();
        $tasks->filter($open);
        if ($queue === 'overdue') $tasks->filter(array('isoverdue' => 1));
        if ($queue === 'assigned') $tasks->filter(array('staff_id' => $thisstaff->getId()));
    }
    $tasks->filter(new Q(TaskModel::getStaffVisibility($thisstaff)));

    $sorts = array('created' => 'created', 'updated' => 'updated', 'due' => 'duedate', 'closed' => 'closed',
        'number' => 'number', 'title' => 'cdata__title', 'dept' => 'dept__name');
    $sort = (isset($_GET['sort']) && isset($sorts[$_GET['sort']])) ? $_GET['sort'] : 'created';
    $desc = isset($_GET['dir']) ? strtolower($_GET['dir']) === 'desc' : true;

    if (isset($_GET['export'])) {
        // the export holds only what the agent may already see (saveTasks adds the visibility filter)
        require_once(INCLUDE_DIR.'class.export.php');
        if (!Export::saveTasks($tasks, 'tasks-' . date('Ymd') . '.csv', 'csv'))
            app_json(array('error' => 'export', 'message' => __('Unable to dump query results.') . ' ' . __('Internal error occurred')), 500);
        exit;
    }

    $total = $tasks->count();
    $page = isset($_GET['p']) && is_numeric($_GET['p']) ? max(1, (int) $_GET['p']) : 1;
    $pageNav = new Pagenate($total, $page, PAGE_LIMIT);
    $pageNav->paginate($tasks);
    $tasks->values('id', 'number', 'created', 'updated', 'duedate', 'closed', 'staff_id', 'team_id', 'staff__firstname', 'staff__lastname',
        'team__name', 'dept__name', 'cdata__title', 'flags', 'ticket__number', 'ticket__ticket_id');
    if ($sort === 'number')
        $tasks->extra(array('order_by' => array(array(SqlExpression::times(new SqlField('number'), 1), $desc ? QuerySet::DESC : QuerySet::ASC))));
    else
        $tasks->order_by(($desc ? '-' : '') . $sorts[$sort]);

    $rows = array();
    foreach ($tasks as $T) {
        $assignee = $T['staff_id'] ? trim($T['staff__firstname'] . ' ' . $T['staff__lastname']) : ($T['team_id'] ? (string) $T['team__name'] : null);
        $rows[] = array(
            'id' => (int) $T['id'], 'number' => (string) $T['number'], 'title' => (string) $T['cdata__title'],
            'open' => (bool) ($T['flags'] & TaskModel::ISOPEN), 'overdue' => (bool) ($T['flags'] & TaskModel::ISOVERDUE),
            'department' => (string) $T['dept__name'], 'assignee' => $assignee ?: null,
            'ticket' => $T['ticket__ticket_id'] ? array('id' => (int) $T['ticket__ticket_id'], 'number' => (string) $T['ticket__number']) : null,
            'created' => Format::datetime($T['created']), 'updated' => Format::datetime($T['updated']),
            'due' => $T['duedate'] ? Format::datetime($T['duedate']) : null,
            'closed' => $T['closed'] ? Format::datetime($T['closed']) : null,
        );
    }
    app_json(array('rows' => $rows, 'total' => (int) $total, 'page' => (int) $page, 'pageSize' => (int) PAGE_LIMIT,
        'queue' => $queue, 'q' => $q, 'sort' => $sort, 'dir' => $desc ? 'desc' : 'asc', 'stats' => app_task_stats(),
        'can' => array('delete' => (bool) $thisstaff->hasPerm(Task::PERM_DELETE, false), 'assign' => (bool) $thisstaff->hasPerm(Task::PERM_ASSIGN, false),
            'transfer' => (bool) $thisstaff->hasPerm(Task::PERM_TRANSFER, false), 'create' => (bool) $thisstaff->hasPerm(Task::PERM_CREATE, false)),
        'csrf' => $ost->getCSRFToken()));
}

if ($route === 'taskbulk') {
    if ($_SERVER['REQUEST_METHOD'] !== 'POST')
        app_json(array('error' => 'method', 'message' => 'POST required'), 405);
    $in = app_body();
    $act = isset($in['action']) ? $in['action'] : '';
    $ids = isset($in['ids']) && is_array($in['ids']) ? array_slice(array_unique(array_map('intval', $in['ids'])), 0, 200) : array();
    if (!$ids || !in_array($act, array('assign', 'delete', 'transfer'), true))
        app_json(array('error' => 'invalid', 'message' => 'ids and action (assign, transfer, delete) required'), 400);
    $perm = $act === 'delete' ? Task::PERM_DELETE : ($act === 'transfer' ? Task::PERM_TRANSFER : Task::PERM_ASSIGN);
    if (!$thisstaff->hasPerm($perm, false))
        app_json(array('error' => 'perm', 'message' => __('Permission denied')), 403);
    $key = '';
    if ($act === 'assign') {
        $target = isset($in['assignee']) ? (string) $in['assignee'] : '';
        $key = strpos($target, 'team:') === 0 ? 't' . (int) substr($target, 5) : (strpos($target, 'staff:') === 0 ? 's' . (int) substr($target, 6) : '');
        if ($key === '')
            app_json(array('error' => 'invalid', 'message' => __('Unknown assignee')), 422);
    }
    $dept = null;
    if ($act === 'transfer' && !($dept = Dept::lookup((int) (isset($in['deptId']) ? $in['deptId'] : 0))))
        app_json(array('error' => 'invalid', 'message' => __('Department selection is required')), 422);
    $done = $failed = 0;
    foreach ($ids as $id) {
        $task = Task::lookup($id);
        if (!$task || !$task->checkStaffPerm($thisstaff, $perm)) { $failed++; continue; }
        $errors = array();
        if ($act === 'delete')
            $ok = $task->delete();
        elseif ($act === 'transfer') {
            $form = $task->getTransferForm(array('dept' => array($dept->getId()), 'comments' => ''));
            $ok = $form->isValid() && $task->transfer($form, $errors);
        } else {
            $form = AssignmentForm::instantiate(array('assignee' => $key, 'comments' => ''));
            $ok = $task->isOpen() && $form->isValid() && $task->assign($form, $errors);
        }
        $ok ? $done++ : $failed++;
    }
    $thisstaff->resetStats();
    app_json(array('ok' => true, 'done' => $done, 'failed' => $failed));
}

// ---- tasks: the ones of a ticket, opened, created and worked on from the ticket page
function app_find_task($id, $perm = null) {
    global $thisstaff;
    $task = $id ? Task::lookup((int) $id) : null;
    if (!$task || !$task->checkStaffPerm($thisstaff, $perm))
        app_json(array('error' => 'task', 'message' => $perm ? __('Permission denied') : __('No such task')), $perm ? 403 : 404);
    return $task;
}

function app_task_page($task) {
    global $thisstaff;
    $thread = array();
    if (($t = $task->getThread()))
        foreach ($t->getEntries()->order_by('id') as $e)
            if (($entry = ThreadEntry::lookup($e->id)))
                $thread[] = app_entry($entry);
    $has = function ($p) use ($task, $thisstaff) { return (bool) $task->checkStaffPerm($thisstaff, $p); };
    $ticket = null;
    if ($task->object_type === 'T' && ($tk = Ticket::lookup($task->object_id)))
        $ticket = array('id' => (int) $tk->getId(), 'number' => (string) $tk->getNumber());
    $dept = $task->getDept();
    return array(
        'id' => (int) $task->getId(),
        'number' => (string) $task->getNumber(),
        'title' => (string) $task->getTitle(),
        'open' => (bool) $task->isOpen(),
        'status' => $task->isOpen() ? __('Open') : __('Closed'),
        'department' => $dept ? (string) $dept->getName() : null,
        'deptId' => $dept ? (int) $dept->getId() : 0,
        'assignee' => ($a = $task->getAssigned()) ? (string) $a : null,
        'assigned' => (bool) $task->isAssigned(),
        'mine' => (bool) ($task->getStaffId() && $task->getStaffId() == $thisstaff->getId()),
        'created' => Format::datetime($task->getCreateDate()),
        'due' => $task->getDueDate() ? Format::datetime($task->getDueDate()) : null,
        'closed' => $task->getCloseDate() ? Format::datetime($task->getCloseDate()) : null,
        'overdue' => (bool) $task->isOverdue(),
        'ticket' => $ticket,
        'thread' => $thread,
        'can' => array(
            'reply' => $has(Task::PERM_REPLY),
            'close' => $has(Task::PERM_CLOSE),
            'reopen' => $has(Task::PERM_CREATE),
            'assign' => $has(Task::PERM_ASSIGN),
            'edit' => $has(Task::PERM_EDIT),
            'transfer' => $has(Task::PERM_TRANSFER),
            'delete' => $has(Task::PERM_DELETE),
        ),
        'audit' => $thisstaff->isAdmin() && PluginManager::auditPlugin() ? true : false,
        'csrf' => $GLOBALS['ost']->getCSRFToken(),
    );
}

// the editable fields of a task (title, description and any custom fields), grouped by form
function app_task_fields($task) {
    $groups = array();
    foreach (DynamicFormEntry::forObject($task->getId(), ObjectModel::OBJECT_TYPE_TASK) as $entry) {
        $entry->addMissingFields();
        $list = array();
        foreach ($entry->getFields() as $f) {
            if (!$f->isVisibleToStaff() || !$f->isEditableToStaff()) continue;
            $info = app_field_info(null, $f, $f->get('id'), $f->getAnswer());
            $info['editable'] = true;
            $list[] = $info;
        }
        if ($list) $groups[] = array('title' => (string) $entry->getTitle(), 'fields' => $list);
    }
    return $groups;
}

if ($route === 'taskfields') {
    $task = app_find_task(isset($_GET['id']) ? $_GET['id'] : 0, Task::PERM_EDIT);
    app_json(array('groups' => app_task_fields($task)));
}

if ($route === 'taskset') {
    if ($_SERVER['REQUEST_METHOD'] !== 'POST')
        app_json(array('error' => 'method', 'message' => 'POST required'), 405);
    $in = app_body();
    $task = app_find_task(isset($in['id']) ? $in['id'] : 0, Task::PERM_EDIT);
    $forms = DynamicFormEntry::forObject($task->getId(), ObjectModel::OBJECT_TYPE_TASK);
    $vars = app_org_source($forms, (array) (isset($in['values']) ? $in['values'] : array()));
    $note = trim((string) (isset($in['note']) ? $in['note'] : ''));
    if ($note !== '') $vars['note'] = new TextThreadEntryBody($note);
    $errors = array();
    if (!$forms || !$task->update($forms, $vars, $errors))
        app_json(array('error' => 'invalid', 'message' => app_org_error($errors, sprintf(__('Unable to update %s.'), __('this task')))), 422);
    app_json(array('ok' => true, 'task' => app_task_page(Task::lookup($task->getId()))));
}

if ($route === 'taskprint') {
    $task = app_find_task(isset($_GET['id']) ? $_GET['id'] : 0);
    $size = isset($_GET['psize']) && in_array($_GET['psize'], array('Letter', 'Legal', 'A4', 'A3'), true) ? $_GET['psize'] : null;
    $task->pdfExport($size ? array('psize' => $size) : array());
    exit;
}

if ($route === 'task') {
    app_json(app_task_page(app_find_task(isset($_GET['id']) ? $_GET['id'] : 0)));
}

if ($route === 'taskcreate') {
    if ($_SERVER['REQUEST_METHOD'] !== 'POST')
        app_json(array('error' => 'method', 'message' => 'POST required'), 405);
    if (!$thisstaff->hasPerm(Task::PERM_CREATE, false))
        app_json(array('error' => 'perm', 'message' => __('Permission denied')), 403);
    $in = app_body();
    // a task usually belongs to a ticket, but it can also stand alone (then it needs a department)
    $ticket = !empty($in['ticket']) ? app_find_ticket($in['ticket']) : null;
    $title = trim((string) (isset($in['title']) ? $in['title'] : ''));
    $text = trim((string) (isset($in['description']) ? $in['description'] : ''));
    $errors = array();
    if ($title === '') $errors['title'] = __('Title is required');
    if ($text === '') $errors['description'] = __('Description is required');
    $deptId = !empty($in['deptId']) ? (int) $in['deptId'] : ($ticket ? (int) $ticket->getDeptId() : 0);
    if (!($dept = Dept::lookup($deptId)) || !$dept->isActive())
        $errors['dept'] = __('Select an active department');
    $due = null;
    if (!empty($in['duedate'])) {
        $ts = strtotime((string) $in['duedate']);
        if (!$ts || $ts < time()) $errors['duedate'] = __('Due date must be in the future');
        else $due = date('Y-m-d H:i', $ts);
    }
    $assignee = null;
    if (!empty($in['assignee'])) {
        $a = (string) $in['assignee'];
        $assignee = strpos($a, 'team:') === 0 ? Team::lookup((int) substr($a, 5)) : Staff::lookup((int) substr($a, 6));
        if (!$assignee) $errors['assignee'] = __('Unknown assignee');
    }
    $files = app_uploads($errors);
    if ($errors)
        app_json(array('error' => 'invalid', 'message' => reset($errors), 'errors' => $errors), 422);
    $vars = array(
        'object_id' => $ticket ? $ticket->getId() : 0, 'object_type' => $ticket ? 'T' : '',
        'title' => $title, 'description' => new TextThreadEntryBody($text),
        'default_formdata' => array('title' => $title, 'description' => $text),
        'internal_formdata' => array('dept_id' => $deptId, 'duedate' => $due, 'assignee' => $assignee),
        'staffId' => $thisstaff->getId(), 'poster' => $thisstaff, 'ip_address' => $_SERVER['REMOTE_ADDR'],
        'files' => $files,
    );
    $task = Task::create($vars);
    if (!$task)
        app_json(array('error' => 'invalid', 'message' => sprintf('%s - %s', __('Error adding task'), __('Please try again!'))), 422);
    app_json(array('ok' => true, 'id' => (int) $task->getId()));
}

if ($route === 'taskpost') {
    if ($_SERVER['REQUEST_METHOD'] !== 'POST')
        app_json(array('error' => 'method', 'message' => 'POST required'), 405);
    $in = app_body();
    $task = app_find_task(isset($in['id']) ? $in['id'] : 0);
    $kind = isset($in['kind']) ? $in['kind'] : '';
    $text = trim((string) (isset($in['text']) ? $in['text'] : ''));
    $errors = array();
    $files = app_uploads($errors);
    if ($errors)
        app_json(array('error' => 'invalid', 'message' => reset($errors), 'errors' => $errors), 422);
    if ($text === '')
        app_json(array('error' => 'invalid', 'message' => $kind === 'reply' ? __('Response required') : __('Note content is required')), 422);
    $body = new TextThreadEntryBody($text);
    $status = isset($in['status']) && in_array($in['status'], array('open', 'closed'), true) ? $in['status'] : null;
    if ($kind === 'reply') {
        if (!$task->checkStaffPerm($thisstaff, Task::PERM_REPLY))
            app_json(array('error' => 'perm', 'message' => __('Action denied. Contact admin for access')), 403);
        $vars = array('response' => $body, 'files' => $files);
        if ($status && (($status === 'closed') === $task->isOpen())) $vars['task:status'] = $status;
        $entry = $task->postReply($vars, $errors, false);
    } elseif ($kind === 'note') {
        $vars = array('note' => $body, 'title' => isset($in['title']) ? trim((string) $in['title']) : '', 'files' => $files);
        if ($status && (($status === 'closed') === $task->isOpen())) $vars['task:status'] = $status;
        $entry = $task->postNote($vars, $errors, $thisstaff);
    } else
        app_json(array('error' => 'kind', 'message' => 'kind must be reply or note'), 400);
    if ($entry && !$errors)
        app_json(array('ok' => true, 'task' => app_task_page(Task::lookup($task->getId()))));
    app_json(array('error' => 'invalid', 'message' => reset($errors) ?: __('Unable to post'), 'errors' => $errors), 422);
}

if ($route === 'taskact') {
    if ($_SERVER['REQUEST_METHOD'] !== 'POST')
        app_json(array('error' => 'method', 'message' => 'POST required'), 405);
    $in = app_body();
    $act = isset($in['action']) ? $in['action'] : '';
    $errors = array();
    if ($act === 'close' || $act === 'reopen') {
        $task = app_find_task(isset($in['id']) ? $in['id'] : 0, $act === 'close' ? Task::PERM_CLOSE : Task::PERM_CREATE);
        $comments = trim((string) (isset($in['comments']) ? $in['comments'] : ''));
        if (!$task->setStatus($act === 'close' ? 'closed' : 'open', $comments, $errors) && !$errors) {
            if (($act === 'close') === $task->isOpen())
                $errors['err'] = $act === 'close' ? __('Unable to close the task') : __('Unable to reopen the task');
        }
    } elseif ($act === 'assign') {
        $task = app_find_task(isset($in['id']) ? $in['id'] : 0, Task::PERM_ASSIGN);
        $target = isset($in['assignee']) ? (string) $in['assignee'] : '';
        $key = strpos($target, 'team:') === 0 ? 't' . (int) substr($target, 5) : (strpos($target, 'staff:') === 0 ? 's' . (int) substr($target, 6) : '');
        if ($key === '')
            $errors['err'] = __('Unknown assignee');
        else {
            $form = AssignmentForm::instantiate(array('assignee' => $key, 'comments' => ''));
            if (!$form->isValid() || !$task->assign($form, $errors))
                $errors['err'] = isset($errors['err']) ? $errors['err'] : __('Unable to assign task');
        }
    } elseif ($act === 'transfer') {
        $task = app_find_task(isset($in['id']) ? $in['id'] : 0, Task::PERM_TRANSFER);
        $dept = Dept::lookup((int) (isset($in['deptId']) ? $in['deptId'] : 0));
        if (!$dept)
            app_json(array('error' => 'invalid', 'message' => __('Department selection is required')), 422);
        $comments = trim((string) (isset($in['comments']) ? $in['comments'] : ''));
        $form = $task->getTransferForm(array(
            'dept' => array($dept->getId()),
            'refer' => !empty($in['refer']),
            'comments' => $comments === '' ? '' : '<p>' . nl2br(Format::htmlchars($comments)) . '</p>',
        ));
        if (!$form->isValid() || !$task->transfer($form, $errors))
            $errors['err'] = reset($errors) ?: __('Unable to transfer task');
    } elseif ($act === 'claim') {
        $task = app_find_task(isset($in['id']) ? $in['id'] : 0, Task::PERM_ASSIGN);
        if ($task->isAssigned())
            $errors['err'] = sprintf(__('%s is currently assigned to <b>%s</b>'), __('This task'), $task->getAssigned());
        elseif (!($form = $task->getClaimForm(array('assignee' => array('s' . $thisstaff->getId()))))
                || !$form->isValid() || !$task->claim($form, $errors))
            $errors['err'] = isset($errors['err']) ? $errors['err'] : __('Unable to claim task');
    } elseif ($act === 'delete') {
        $task = app_find_task(isset($in['id']) ? $in['id'] : 0, Task::PERM_DELETE);
        $comments = trim((string) (isset($in['comments']) ? $in['comments'] : ''));
        if (!$task->delete($comments))
            app_json(array('error' => 'invalid', 'message' => __('Unable to delete task')), 422);
        $thisstaff->resetStats();
        app_json(array('ok' => true, 'deleted' => true));
    } else
        app_json(array('error' => 'action', 'message' => 'Unknown action'), 400);
    if ($errors)
        app_json(array('error' => 'invalid', 'message' => strip_tags((string) reset($errors))), 422);
    $thisstaff->resetStats();
    app_json(array('ok' => true, 'task' => app_task_page(Task::lookup($task->getId()))));
}

// ---- knowledge base: browse and search FAQs, read and manage articles, categories and canned responses
function app_kb_manage() {
    global $thisstaff;
    return (bool) $thisstaff->hasPerm(FAQ::PERM_MANAGE);
}

function app_kb_need_manage() {
    if (!app_kb_manage())
        app_json(array('error' => 'perm', 'message' => __('Action denied. Contact admin for access')), 403);
}

function app_kb_post() {
    if ($_SERVER['REQUEST_METHOD'] !== 'POST')
        app_json(array('error' => 'method', 'message' => 'POST required'), 405);
}

function app_kb_category_row($C) {
    return array('id' => (int) $C->getId(), 'name' => (string) $C->getLocalName(), 'fullName' => (string) $C->getFullName(),
        'type' => (string) $C->getVisibilityDescription(), 'public' => (int) $C->ispublic, 'faqs' => (int) $C->getNumFAQs(),
        'updated' => Format::datetime($C->getUpdateDate()), 'parent' => $C->category_pid ? (int) $C->category_pid : 0);
}

function app_kb_faq_row($F, $excerpt = false) {
    $row = array('id' => (int) $F->getId(), 'question' => (string) $F->getLocalQuestion(), 'visibility' => (string) $F->getVisibilityDescription(),
        'published' => (bool) $F->isPublished(), 'attachments' => $F->getLocalAttachments()->count() > 0, 'updated' => Format::datetime($F->getUpdateDate()),
        'category' => $F->getCategory() ? array('id' => (int) $F->getCategoryId(), 'name' => (string) $F->getCategory()->getFullName()) : null);
    if ($excerpt) {
        // the first words of the answer, as plain text
        $txt = trim(preg_replace('/\s+/', ' ', html_entity_decode(strip_tags((string) $F->getLocalAnswer()), ENT_QUOTES, 'UTF-8')));
        $row['excerpt'] = mb_strimwidth($txt, 0, 170, '…', 'UTF-8');
    }
    return $row;
}

// an article the agent may see: one that belongs to help topics is hidden when the agent has none of them
function app_kb_faq_visible($F, $staffTopics) {
    if ($staffTopics === null || !($ids = $F->getHelpTopicsIds()))
        return true;
    foreach ($ids as $v)
        if (array_key_exists($v, $staffTopics)) return true;
    return false;
}

// the help topics this agent may filter by (all of them for agents with department-wide access)
function app_kb_topics() {
    global $thisstaff;
    return $thisstaff->hasPerm(Dept::PERM_DEPT) ? null : $thisstaff->getTopicNames(false);
}

if ($route === 'kb') {
    $cid = isset($_GET['cid']) ? (int) $_GET['cid'] : 0;
    $q = trim((string) (isset($_GET['q']) ? $_GET['q'] : ''));
    $topic = isset($_GET['topic']) ? (int) $_GET['topic'] : 0;
    $out = array('can' => array('manage' => app_kb_manage()), 'csrf' => $ost->getCSRFToken());

    // the choices for the search filters
    $total = FAQ::objects()->count();
    $cats = Category::objects()->annotate(array('faq_count' => SqlAggregate::COUNT('faqs')))->filter(array('faq_count__gt' => 0))->order_by('name');
    $out['filters'] = array('total' => (int) $total, 'categories' => array(), 'topics' => array());
    foreach ($cats as $C)
        $out['filters']['categories'][] = array('id' => (int) $C->getId(), 'name' => (string) $C->getFullName(), 'count' => (int) $C->faq_count);
    $staffTopics = app_kb_topics();
    $topics = Topic::objects()->annotate(array('faq_count' => SqlAggregate::COUNT('faqs')))->filter(array('faq_count__gt' => 0))->all();
    usort($topics, function ($a, $b) { return strcmp($a->getFullName(), $b->getFullName()); });
    foreach ($topics as $T)
        if (!$staffTopics || array_key_exists($T->getId(), $staffTopics))
            $out['filters']['topics'][] = array('id' => (int) $T->getId(), 'name' => (string) $T->getFullName(), 'count' => (int) $T->faq_count);

    if ($q !== '' || $topic) {
        $faqs = FAQ::objects()->annotate(array('attachment_count' => SqlAggregate::COUNT('attachments'), 'topic_count' => SqlAggregate::COUNT('topics')))->order_by('question');
        if ($cid) $faqs->filter(array('category_id' => $cid));
        if ($topic) $faqs->filter(array('topics__topic_id' => $topic));
        if ($q !== '')
            $faqs->filter(Q::ANY(array('question__contains' => $q, 'answer__contains' => $q, 'keywords__contains' => $q,
                'category__name__contains' => $q, 'category__description__contains' => $q)));
        $rows = array();
        foreach ($faqs as $F) $rows[] = app_kb_faq_row($F);
        $out['mode'] = 'search';
        $out['faqs'] = $rows;
        app_json($out);
    }

    if ($cid) {
        $C = Category::lookup($cid);
        if (!$C)
            app_json(array('error' => 'category', 'message' => __('Unknown or invalid FAQ category')), 404);
        $children = array();
        foreach ($C->children as $c) $children[] = app_kb_category_row($c);
        $rows = array();
        foreach ($C->faqs as $F) {
            if (!app_kb_faq_visible($F, $staffTopics)) continue;
            $rows[] = app_kb_faq_row($F, true);
        }
        $out['mode'] = 'category';
        $out['category'] = app_kb_category_row($C) + array('description' => (string) Format::safe_html($C->getLocalDescriptionWithImages()), 'children' => $children);
        $out['faqs'] = $rows;
        app_json($out);
    }

    $cats = Category::objects()->annotate(array('faq_count' => SqlAggregate::COUNT('faqs')))->filter(array('category_pid__isnull' => true));
    $cats->sort(function ($a) { return $a->getLocalName(); });
    $rows = array();
    foreach ($cats as $C) {
        $children = array();
        foreach ($C->children as $c) $children[] = app_kb_category_row($c);
        // the latest articles of the category, for its card
        $top = array();
        foreach (FAQ::objects()->filter(array('category_id' => $C->getId()))->order_by('-updated')->limit(25) as $F) {
            if (!app_kb_faq_visible($F, $staffTopics)) continue;
            $top[] = array('id' => (int) $F->getId(), 'question' => (string) $F->getLocalQuestion());
            if (count($top) >= 3) break;
        }
        $rows[] = app_kb_category_row($C) + array('description' => (string) Format::safe_html($C->getLocalDescriptionWithImages()), 'children' => $children, 'top' => $top);
    }
    // the most recently changed articles, for the side list
    $recent = array();
    foreach (FAQ::objects()->order_by('-updated')->limit(30) as $F) {
        if (!app_kb_faq_visible($F, $staffTopics)) continue;
        $recent[] = app_kb_faq_row($F);
        if (count($recent) >= 6) break;
    }
    $out['mode'] = 'home';
    $out['categories'] = $rows;
    $out['recent'] = $recent;
    app_json($out);
}

function app_kb_find_faq($id) {
    $faq = $id ? FAQ::lookup((int) $id) : null;
    if (!$faq)
        app_json(array('error' => 'faq', 'message' => sprintf(__('%s: Unknown or invalid'), __('FAQ article'))), 404);
    return $faq;
}

function app_kb_faq_page($faq) {
    global $cfg;
    $cat = $faq->getCategory();
    $files = array();
    foreach ($faq->getLocalAttachments()->all() as $att)
        $files[] = array('id' => (int) $att->getId(), 'fileId' => (int) $att->file_id, 'name' => (string) $att->getFilename(), 'size' => (int) $att->file->size,
            'url' => (string) $att->file->getDownloadUrl(array('id' => $att->getId())));
    $manage = app_kb_manage();
    $topics = array();
    foreach ($faq->getHelpTopics() as $T) $topics[] = array('id' => (int) $T->topic->getId(), 'name' => (string) $T->topic->getFullName());
    return array(
        'id' => (int) $faq->getId(),
        'question' => (string) $faq->getLocalQuestion(),
        'html' => (string) Format::safe_html($faq->getLocalAnswerWithImages()),
        'category' => $cat ? array('id' => (int) $cat->getId(), 'name' => (string) $cat->getFullName(), 'public' => (bool) $cat->isPublic()) : null,
        'visibility' => (string) $faq->getVisibilityDescription(),
        'ispublished' => (int) $faq->ispublished,
        'published' => (bool) $faq->isPublished(),
        'updated' => Format::datetime($faq->getUpdateDate()),
        'attachments' => $files,
        'topics' => $topics,
        'can' => array('manage' => $manage),
        'csrf' => $GLOBALS['ost']->getCSRFToken(),
    );
}

if ($route === 'faq') {
    app_json(app_kb_faq_page(app_kb_find_faq(isset($_GET['id']) ? $_GET['id'] : 0)));
}

if ($route === 'faqprint') {
    $faq = app_kb_find_faq(isset($_GET['id']) ? $_GET['id'] : 0);
    $faq->printPdf();
    exit;
}

// languages the knowledgebase is translated into (besides the main one)
function app_kb_langs() {
    global $cfg;
    $out = array();
    $pri = $cfg->getPrimaryLanguage();
    foreach ($cfg->getSecondaryLanguages() as $l)
        if (strcasecmp($l, $pri))
            $out[] = array('code' => $l, 'name' => (string) Internationalization::getLanguageDescription($l));
    return array('primary' => (string) Internationalization::getLanguageDescription($pri), 'others' => $out);
}

// translations sent by the form: only the configured languages, with their texts
function app_kb_trans($in, $fields) {
    $trans = array();
    foreach (app_kb_langs()['others'] as $l) {
        $t = isset($in['trans'][$l['code']]) && is_array($in['trans'][$l['code']]) ? $in['trans'][$l['code']] : array();
        foreach ($fields as $f) $trans[$l['code']][$f] = isset($t[$f]) ? (string) $t[$f] : '';
    }
    return $trans;
}

// what the article form needs: categories, topics and, when editing, the stored values
if ($route === 'faqform') {
    app_kb_need_manage();
    $faq = !empty($_GET['id']) ? app_kb_find_faq($_GET['id']) : null;
    $cats = array();
    foreach (Category::objects() as $C)
        $cats[] = array('id' => (int) $C->getId(), 'name' => sprintf('%s (%s)', Category::getNameById($C->getId()), $C->isPublic() ? __('Public') : __('Private')));
    $tops = array();
    foreach ((array) $thisstaff->getTopicNames() as $id => $name) $tops[] = array('id' => (int) $id, 'name' => (string) $name);
    $files = array();
    if ($faq)
        foreach ($faq->getAttachments()->getSeparates('') as $att)
            $files[] = array('fileId' => (int) $att->file_id, 'name' => (string) $att->getFilename(), 'size' => (int) $att->file->size);
    $trans = array();
    if ($faq)
        foreach ($faq->getAllTranslations() as $T) {
            $d = $T->getComplex();
            $trans[$T->lang] = array('question' => (string) ($d['question'] ?? ''), 'answer' => Format::viewableImages((string) ($d['answer'] ?? ''), array('type' => 'F', 'object_id' => $faq->getId())));
        }
    app_json(array(
        'categories' => $cats, 'topics' => $tops, 'langs' => app_kb_langs(),
        'values' => $faq ? array('id' => (int) $faq->getId(), 'question' => (string) $faq->getQuestion(), 'answer' => Format::viewableImages((string) $faq->getAnswer(), array('type' => 'F', 'object_id' => $faq->getId())), 'notes' => Format::viewableImages((string) $faq->getNotes()), 'trans' => $trans,
            'category_id' => (int) $faq->getCategoryId(), 'ispublished' => (int) $faq->ispublished, 'topics' => array_map('intval', $faq->getHelpTopicsIds()), 'files' => $files) : null,
    ));
}

if ($route === 'faqsave') {
    app_kb_post();
    app_kb_need_manage();
    $in = app_body();
    $faq = !empty($in['id']) ? app_kb_find_faq($in['id']) : null;
    $errors = array();
    $new = app_uploads($errors);
    if ($errors)
        app_json(array('error' => 'invalid', 'message' => reset($errors), 'errors' => $errors), 422);
    $vars = array(
        'id' => $faq ? $faq->getId() : 0,
        'question' => (string) (isset($in['question']) ? $in['question'] : ''),
        'answer' => (string) (isset($in['answer']) ? $in['answer'] : ''),
        'notes' => (string) (isset($in['notes']) ? $in['notes'] : ''),
        'category_id' => isset($in['category_id']) ? (int) $in['category_id'] : 0,
        'ispublished' => isset($in['ispublished']) ? max(0, min(2, (int) $in['ispublished'])) : 0,
        'topics' => array_map('intval', (array) (isset($in['topics']) ? $in['topics'] : array())),
        'trans' => app_kb_trans($in, array('question', 'answer')),
    );
    // the files the article keeps; new ones are added after the article is saved
    $keep = array();
    foreach ((array) (isset($in['keep']) ? $in['keep'] : array()) as $fid) $keep[(int) $fid] = true;
    if ($faq) $vars['files'] = $keep;
    $isNew = !$faq;
    if ($isNew) $faq = FAQ::create();
    if (!$faq->update($vars, $errors))
        app_json(array('error' => 'invalid', 'message' => app_org_error($errors, sprintf('%s %s', sprintf($isNew ? __('Unable to add %s.') : __('Unable to update %s.'), __('this FAQ article')), __('Correct any errors below and try again.'))), 'errors' => $errors), 422);
    if ($new) $faq->getAttachments()->upload($new);
    $type = array('type' => $isNew ? 'created' : 'edited');
    Signal::send($isNew ? 'object.created' : 'object.edited', $faq, $type);
    Draft::deleteForNamespace($isNew ? 'faq' : 'faq.' . $faq->getId(), $isNew ? $thisstaff->getId() : null);
    app_json(array('ok' => true, 'id' => (int) $faq->getId()));
}

if ($route === 'faqact') {
    app_kb_post();
    app_kb_need_manage();
    $in = app_body();
    $faq = app_kb_find_faq(isset($in['id']) ? $in['id'] : 0);
    $act = isset($in['action']) ? $in['action'] : '';
    if ($act === 'publish') {
        if (!$faq->publish()) app_json(array('error' => 'invalid', 'message' => sprintf(__('Unable to publish %s. Try editing it.'), __('this FAQ article'))), 422);
    } elseif ($act === 'unpublish') {
        if (!$faq->unpublish()) app_json(array('error' => 'invalid', 'message' => sprintf(__('Unable to unpublish %s. Try editing it.'), __('this FAQ article'))), 422);
    } elseif ($act === 'delete') {
        $cid = (int) $faq->getCategoryId();
        if (!$faq->delete()) app_json(array('error' => 'invalid', 'message' => sprintf(__('Unable to delete %s.'), __('this FAQ article'))), 422);
        app_json(array('ok' => true, 'deleted' => true, 'category' => $cid));
    } else
        app_json(array('error' => 'action', 'message' => 'Unknown action'), 400);
    app_json(array('ok' => true, 'faq' => app_kb_faq_page(FAQ::lookup($faq->getId()))));
}

// ---- categories (manage FAQs permission)
if ($route === 'catlist') {
    app_kb_need_manage();
    $cats = Category::objects()->annotate(array('faq_count' => SqlAggregate::COUNT('faqs')));
    $sorts = array('name' => 'name', 'type' => 'ispublic', 'faqs' => 'faq_count', 'updated' => 'updated');
    $sort = isset($_GET['sort'], $sorts[$_GET['sort']]) ? $_GET['sort'] : 'name';
    $desc = isset($_GET['dir']) && strtolower($_GET['dir']) === 'desc';
    $cats->order_by(($desc ? '-' : '') . $sorts[$sort]);
    $rows = array();
    foreach ($cats as $C) $rows[] = app_kb_category_row($C) + array('faqs' => (int) $C->faq_count);
    app_json(array('rows' => $rows, 'sort' => $sort, 'dir' => $desc ? 'desc' : 'asc', 'csrf' => $ost->getCSRFToken()));
}

if ($route === 'cat') {
    app_kb_need_manage();
    $C = !empty($_GET['id']) ? Category::lookup((int) $_GET['id']) : null;
    if (!empty($_GET['id']) && !$C)
        app_json(array('error' => 'category', 'message' => sprintf(__('%s: Unknown or invalid ID.'), __('Category'))), 404);
    $parents = array();
    foreach (Category::objects()->filter(array('category_pid__isnull' => true))->order_by('name') as $P)
        if (!$C || $P->getId() != $C->getId()) $parents[] = array('id' => (int) $P->getId(), 'name' => (string) $P->getFullName());
    $trans = array();
    if ($C)
        foreach ($C->getAllTranslations() as $T) {
            $d = $T->getComplex();
            $trans[$T->lang] = array('name' => (string) ($d['name'] ?? ''), 'description' => Format::viewableImages((string) ($d['description'] ?? '')));
        }
    app_json(array('parents' => $parents, 'langs' => app_kb_langs(), 'values' => $C ? array('id' => (int) $C->getId(), 'name' => (string) $C->getName(), 'ispublic' => (int) $C->ispublic,
        'pid' => (int) $C->category_pid, 'description' => Format::viewableImages((string) $C->getDescription()), 'notes' => Format::viewableImages((string) $C->getNotes()), 'trans' => $trans) : null));
}

if ($route === 'catsave') {
    app_kb_post();
    app_kb_need_manage();
    $in = app_body();
    $C = !empty($in['id']) ? Category::lookup((int) $in['id']) : null;
    if (!empty($in['id']) && !$C)
        app_json(array('error' => 'category', 'message' => sprintf(__('%s: Unknown or invalid'), __('Category'))), 404);
    $isNew = !$C;
    if ($isNew) $C = Category::create();
    $vars = array('id' => $C->category_id ? $C->getId() : 0, 'name' => (string) (isset($in['name']) ? $in['name'] : ''), 'description' => (string) (isset($in['description']) ? $in['description'] : ''),
        'notes' => (string) (isset($in['notes']) ? $in['notes'] : ''), 'pid' => isset($in['pid']) ? (int) $in['pid'] : 0, 'ispublic' => isset($in['ispublic']) ? max(0, min(2, (int) $in['ispublic'])) : 0,
        'trans' => app_kb_trans($in, array('name', 'description')));
    if ($vars['pid'] && $C->category_id && $vars['pid'] == $C->getId()) $vars['pid'] = 0;
    $errors = array();
    if (!$C->update($vars, $errors))
        app_json(array('error' => 'invalid', 'message' => app_org_error($errors, sprintf('%s %s', sprintf($isNew ? __('Unable to add %s.') : __('Unable to update %s.'), __('this category')), __('Correct any errors below and try again.'))), 'errors' => $errors), 422);
    $type = array('type' => $isNew ? 'created' : 'edited');
    Signal::send($isNew ? 'object.created' : 'object.edited', $C, $type);
    app_json(array('ok' => true, 'id' => (int) $C->getId()));
}

if ($route === 'catact') {
    app_kb_post();
    app_kb_need_manage();
    $in = app_body();
    $ids = array_slice(array_unique(array_map('intval', (array) (isset($in['ids']) ? $in['ids'] : array()))), 0, 200);
    $act = isset($in['action']) ? $in['action'] : '';
    if (!$ids || !in_array($act, array('public', 'private', 'delete'), true))
        app_json(array('error' => 'invalid', 'message' => 'ids and action (public, private, delete) required'), 400);
    $done = 0;
    if ($act === 'delete') {
        foreach (Category::objects()->filter(array('category_id__in' => $ids)) as $c) {
            foreach (FAQ::objects()->filter(array('category_id' => $c->getId())) as $faq) $faq->delete();
            if ($c->delete()) $done++;
        }
    } else
        $done = (int) Category::objects()->filter(array('category_id__in' => $ids))->update(array('ispublic' => $act === 'public' ? 1 : 0));
    app_json(array('ok' => true, 'done' => $done, 'failed' => max(0, count($ids) - $done)));
}

// ---- canned responses (premade replies) managed here; the reply box uses the "canned" route
// older responses are plain text: show their line breaks in the editor
function app_html($s) {
    return $s === strip_tags($s) ? nl2br(Format::htmlchars($s)) : $s;
}

function app_canned_allowed() {
    global $thisstaff, $cfg;
    if (!$cfg->isCannedResponseEnabled()) return false;
    foreach ((array) $thisstaff->getRoles() as $r)
        if ($r->hasPerm(Canned::PERM_MANAGE, false)) return true;
    return false;
}

function app_canned_need() {
    if (!app_canned_allowed())
        app_json(array('error' => 'perm', 'message' => __('Action denied. Contact admin for access')), 403);
}

function app_canned_find($id) {
    global $thisstaff;
    $c = $id ? Canned::lookup((int) $id) : null;
    if (!$c)
        app_json(array('error' => 'canned', 'message' => sprintf(__('%s: Unknown or invalid ID.'), __('Canned Response'))), 404);
    if (!$c->staffCanAccess($thisstaff))
        app_json(array('error' => 'perm', 'message' => __('Action denied. Contact admin for access')), 403);
    return $c;
}

if ($route === 'cannedlist') {
    app_canned_need();
    $depts = array();
    if ($thisstaff->getRole()->hasPerm(Canned::PERM_MANAGE, false)) $depts[] = (int) $thisstaff->getDeptId();
    foreach ($thisstaff->dept_access as $da)
        if ($da->role->hasPerm(Canned::PERM_MANAGE, false)) $depts[] = (int) $da->dept->getId();
    $sorts = array('title' => 'canned.title', 'status' => 'canned.isenabled', 'dept' => 'department', 'updated' => 'canned.updated');
    $sort = isset($_GET['sort'], $sorts[$_GET['sort']]) ? $_GET['sort'] : 'title';
    $dir = isset($_GET['dir']) && strtolower($_GET['dir']) === 'desc' ? 'DESC' : 'ASC';
    $sql = 'SELECT canned.*, count(attach.file_id) as files, dept.name as department FROM ' . CANNED_TABLE . ' canned '
        . ' LEFT JOIN ' . DEPT_TABLE . ' dept ON (dept.id=canned.dept_id) '
        . ' LEFT JOIN ' . ATTACHMENT_TABLE . ' attach ON (attach.object_id=canned.canned_id AND attach.`type`=\'C\' AND NOT attach.inline)'
        . sprintf(' WHERE canned.dept_id = 0%s', $depts ? ' OR dept.id IN (' . implode(',', $depts) . ')' : '')
        . ' GROUP BY canned.canned_id ORDER BY ' . $sorts[$sort] . ' ' . $dir;
    $rows = array();
    if (($res = db_query($sql)))
        while ($r = db_fetch_array($res))
            $rows[] = array('id' => (int) $r['canned_id'], 'title' => (string) $r['title'], 'enabled' => (bool) $r['isenabled'],
                'department' => $r['dept_id'] ? (string) $r['department'] : __('All Departments'), 'files' => (int) $r['files'], 'updated' => Format::datetime($r['updated']));
    app_json(array('rows' => $rows, 'sort' => $sort, 'dir' => strtolower($dir), 'csrf' => $ost->getCSRFToken()));
}

if ($route === 'cannedget') {
    app_canned_need();
    $c = !empty($_GET['id']) ? app_canned_find($_GET['id']) : null;
    $depts = array();
    foreach ((array) $thisstaff->getDepartmentNames() as $id => $name)
        if (Canned::staffCanManageDept($thisstaff, $id)) $depts[] = array('id' => (int) $id, 'name' => (string) $name);
    $files = array();
    if ($c)
        foreach ($c->attachments->getSeparates() as $att)
            $files[] = array('fileId' => (int) $att->file_id, 'name' => (string) $att->getFilename(), 'size' => (int) $att->file->size);
    app_json(array('depts' => $depts, 'values' => $c ? array('id' => (int) $c->getId(), 'title' => (string) $c->getTitle(), 'response' => Format::viewableImages(app_html((string) $c->getResponse()), array('type' => 'C', 'object_id' => $c->getId())), 'notes' => (string) $c->getNotes(),
        'isenabled' => (int) $c->isEnabled(), 'dept_id' => (int) $c->getDeptId(), 'files' => $files) : null));
}

if ($route === 'cannedsave') {
    app_kb_post();
    app_canned_need();
    $in = app_body();
    $c = !empty($in['id']) ? app_canned_find($in['id']) : null;
    $deptId = isset($in['dept_id']) ? (int) $in['dept_id'] : 0;
    if (!Canned::staffCanManageDept($thisstaff, $deptId))
        app_json(array('error' => 'perm', 'message' => __('Action denied. Contact admin for access'), 'errors' => array('dept_id' => __('Action denied. Contact admin for access'))), 403);
    $errors = array();
    $new = app_uploads($errors);
    if ($errors)
        app_json(array('error' => 'invalid', 'message' => reset($errors), 'errors' => $errors), 422);
    $isNew = !$c;
    if ($isNew) $c = Canned::create();
    $vars = array('id' => $isNew ? null : $c->getId(), 'title' => (string) (isset($in['title']) ? $in['title'] : ''), 'response' => (string) (isset($in['response']) ? $in['response'] : ''),
        'notes' => (string) (isset($in['notes']) ? $in['notes'] : ''), 'dept_id' => $deptId, 'isenabled' => !empty($in['isenabled']) ? 1 : 0);
    if (!$c->update($vars, $errors) || $errors)
        app_json(array('error' => 'invalid', 'message' => app_org_error($errors, sprintf('%s %s', sprintf($isNew ? __('Unable to add %s.') : __('Unable to update %s.'), __('this canned response')), __('Correct any errors below and try again.'))), 'errors' => $errors), 422);
    $keep = array();
    foreach ((array) (isset($in['keep']) ? $in['keep'] : array()) as $fid) $keep[(int) $fid] = true;
    if ($isNew) {
        if ($new) $c->attachments->upload($new);
    } else {
        $c->attachments->keepOnlyFileIds($keep, false);
        if ($new) $c->attachments->upload($new);
    }
    $type = array('type' => $isNew ? 'created' : 'edited');
    Signal::send($isNew ? 'object.created' : 'object.edited', $c, $type);
    Draft::deleteForNamespace($isNew ? 'canned' : 'canned.' . $c->getId(), $isNew ? $thisstaff->getId() : null);
    app_json(array('ok' => true, 'id' => (int) $c->getId()));
}

if ($route === 'cannedact') {
    app_kb_post();
    app_canned_need();
    $in = app_body();
    $act = isset($in['action']) ? $in['action'] : '';
    $ids = array();
    foreach (array_slice(array_unique(array_map('intval', (array) (isset($in['ids']) ? $in['ids'] : array()))), 0, 200) as $id)
        $ids[] = app_canned_find($id)->getId();
    if (!$ids || !in_array($act, array('enable', 'disable', 'delete'), true))
        app_json(array('error' => 'invalid', 'message' => 'ids and action (enable, disable, delete) required'), 400);
    $done = 0;
    foreach ($ids as $id) {
        $c = Canned::lookup($id);
        if ($act === 'delete') { if ($c && $c->delete()) $done++; }
        else { $c->isenabled = $act === 'enable' ? 1 : 0; if ($c->save()) $done++; }
    }
    app_json(array('ok' => true, 'done' => $done, 'failed' => count($ids) - $done));
}

// ---- the Manage menu (help topics, SLA plans, API keys, pages ...)
if (strncmp($route, 'manage', 6) === 0)
    require(__DIR__ . '/app-manage.php');

// ---- the upgrade wizard
if (strncmp($route, 'upgrade', 7) === 0)
    require(__DIR__ . '/app-upgrade.php');

// ---- the admin panel's screens (agents, teams, roles, departments)
if (strncmp($route, 'admin', 5) === 0)
    require(__DIR__ . '/app-admin.php');

// ---- issues and system status
function app_issue_staff($id) {
    static $c = array();
    if (!$id) return __('System');
    if (!isset($c[$id])) $c[$id] = ($st = Staff::lookup($id)) ? (string) $st->getName() : __('Agent');
    return $c[$id];
}
function app_issue_dt($ts) { return $ts ? (string) Format::datetime($ts) : ''; }
function app_issue_row($i) {
    $sv = array();
    foreach (Issue::issueServices($i['id']) as $x) $sv[] = array('id' => (int) $x['id'], 'name' => (string) $x['name']);
    return array('id' => (int) $i['id'], 'title' => (string) $i['title'], 'severity' => $i['severity'], 'severityLabel' => Issue::severityLabel($i['severity']),
        'stage' => $i['stage'], 'stageLabel' => Issue::stageLabel($i['stage']), 'services' => $sv, 'updated' => app_issue_dt($i['updated']));
}
function app_issue_need($id) {
    $i = $id ? Issue::get((int) $id) : null;
    if (!$i) app_json(array('error' => 'issue', 'message' => sprintf(__('%s: Unknown or invalid ID.'), __('Issue'))), 404);
    return $i;
}
function app_issue_admin() {
    global $thisstaff;
    if (!$thisstaff->isAdmin()) app_json(array('error' => 'denied', 'message' => __('Access Denied')), 403);
}
function app_issue_post() {
    if ($_SERVER['REQUEST_METHOD'] !== 'POST') app_json(array('error' => 'method', 'message' => 'POST required'), 405);
}
function app_issue_labels($map) {
    $o = array();
    foreach ($map as $k => $v) $o[] = array('value' => (string) $k, 'label' => __($v));
    return $o;
}

if (in_array($route, array('issues', 'issue', 'issuesave', 'issueupdate', 'issueupdateedit', 'issueupdatedel', 'issuedelete', 'issuevis', 'issuenotifytest', 'issueservices', 'issueservice'), true))
    Issue::ensureSchema();

if ($route === 'issues') {
    $rows = array();
    foreach (Issue::listIssues() as $i) $rows[] = app_issue_row($i);
    $svc = array();
    foreach (Issue::services() as $s) $svc[] = array('id' => (int) $s['id'], 'name' => (string) $s['name']);
    $out = array('overall' => Issue::overall(), 'rows' => $rows, 'services' => $svc, 'admin' => (bool) $thisstaff->isAdmin(),
        'severities' => app_issue_labels(Issue::$severities), 'stages' => app_issue_labels(Issue::$stages), 'csrf' => $ost->getCSRFToken());
    if ($thisstaff->isAdmin()) {
        $lm = Issue::lastMail();
        $out['public'] = (bool) Issue::isPublic();
        $out['subscribers'] = Issue::subscriberCounts();
        $out['lastMail'] = !empty($lm['time']) ? array('ok' => !empty($lm['ok']), 'time' => app_issue_dt(date('Y-m-d H:i:s', $lm['time'])), 'error' => (string) ($lm['error'] ?? '')) : null;
    }
    app_json($out);
}

if ($route === 'issue') {
    $i = app_issue_need(isset($_GET['id']) ? $_GET['id'] : 0);
    $ups = array();
    foreach (Issue::updates($i['id']) as $u)
        $ups[] = array('id' => (int) $u['id'], 'staff' => app_issue_staff($u['staff_id']), 'created' => app_issue_dt($u['created']), 'stage' => $u['stage'],
            'stageLabel' => $u['stage'] ? Issue::stageLabel($u['stage']) : '', 'public' => (bool) $u['is_public'], 'body' => (string) $u['body'],
            'canTouch' => (bool) ($thisstaff->isAdmin() || $u['staff_id'] == $thisstaff->getId()));
    $row = app_issue_row($i);
    app_json(array('issue' => $row + array('description' => (string) $i['description'], 'created' => app_issue_dt($i['created']), 'by' => app_issue_staff($i['staff_id']),
        'resolved' => $i['resolved'] ? app_issue_dt($i['resolved']) : ''), 'updates' => $ups, 'admin' => (bool) $thisstaff->isAdmin(), 'csrf' => $ost->getCSRFToken()));
}

if ($route === 'issuesave') {
    app_issue_post();
    $in = app_body();
    $title = trim((string) (isset($in['title']) ? $in['title'] : ''));
    $sev = isset($in['severity']) ? (string) $in['severity'] : 'minor';
    $svcs = array_map('intval', (array) (isset($in['services']) ? $in['services'] : array()));
    $errors = array();
    if ($title === '') $errors['title'] = __('A title is required');
    $i = !empty($in['id']) ? app_issue_need($in['id']) : null;
    // an issue is changed by the agent who posted it or by an administrator
    if ($i && !$thisstaff->isAdmin() && (int) $i['staff_id'] !== (int) $thisstaff->getId())
        app_json(array('error' => 'denied', 'message' => __('Access Denied')), 403);
    if (!$errors && !$i && Issue::services() && !array_filter($svcs)) $errors['services'] = __('Choose the system this issue affects');
    if ($errors) app_json(array('error' => 'invalid', 'message' => reset($errors), 'errors' => $errors), 422);
    if ($i) {
        Issue::edit($i['id'], $title, $sev, $svcs);
        $id = (int) $i['id'];
    } else {
        $desc = trim((string) (isset($in['description']) ? $in['description'] : ''));
        $id = Issue::create($title, $desc, $sev, $thisstaff->getId(), $svcs);
        if ($desc !== '') Issue::addUpdate($id, $desc, true, 'investigating', $thisstaff->getId());
    }
    app_json(array('ok' => true, 'id' => (int) $id));
}

if ($route === 'issueupdate') {
    app_issue_post();
    $in = app_body();
    $i = app_issue_need(isset($in['id']) ? $in['id'] : 0);
    $body = trim((string) (isset($in['body']) ? $in['body'] : ''));
    $stage = isset($in['stage']) ? (string) $in['stage'] : '';
    if ($body !== '' || ($stage && $stage != $i['stage'])) {
        if ($body === '') $body = sprintf(__('Status changed to %s'), Issue::stageLabel($stage));
        Issue::addUpdate($i['id'], $body, !empty($in['is_public']), $stage ?: null, $thisstaff->getId());
    }
    app_json(array('ok' => true));
}

if ($route === 'issueupdateedit' || $route === 'issueupdatedel') {
    app_issue_post();
    $in = app_body();
    $u = Issue::getUpdate((int) (isset($in['uid']) ? $in['uid'] : 0));
    if (!$u || !($thisstaff->isAdmin() || $u['staff_id'] == $thisstaff->getId()))
        app_json(array('error' => 'denied', 'message' => __('Access Denied')), 403);
    if ($route === 'issueupdatedel')
        Issue::deleteUpdate($u['id']);
    else {
        $body = trim((string) (isset($in['body']) ? $in['body'] : ''));
        if ($body === '') app_json(array('error' => 'invalid', 'message' => __('The update cannot be empty')), 422);
        Issue::editUpdate($u['id'], $body, !empty($in['is_public']));
    }
    app_json(array('ok' => true));
}

if ($route === 'issuedelete') {
    app_issue_post();
    app_issue_admin();
    $in = app_body();
    $i = app_issue_need(isset($in['id']) ? $in['id'] : 0);
    Issue::delete($i['id']);
    app_json(array('ok' => true));
}

if ($route === 'issuevis') {
    app_issue_post();
    app_issue_admin();
    $in = app_body();
    Issue::setPublic(!empty($in['public']));
    app_json(array('ok' => true, 'public' => (bool) Issue::isPublic()));
}

if ($route === 'issuenotifytest') {
    app_issue_post();
    app_issue_admin();
    $to = $thisstaff->getEmail();
    if (Issue::mail($to, __('Test: status notifications'), __("This is a test of the status page email notifications. If you can read it, subscribers can be emailed too.")))
        app_json(array('ok' => true, 'message' => sprintf(__('A test email was handed to the mail system for %s. Check that inbox (and spam).'), $to)));
    $lm = Issue::lastMail();
    app_json(array('error' => 'mail', 'message' => sprintf(__('The test email could not be sent: %s'), isset($lm['error']) ? $lm['error'] : '')), 502);
}

if ($route === 'issueservices') {
    $rows = array();
    foreach (Issue::services() as $s)
        $rows[] = array('id' => (int) $s['id'], 'name' => (string) $s['name'], 'description' => (string) $s['description'], 'state' => $s['state'], 'stateLabel' => Issue::stateLabel($s['state']),
            // where a check connects to and what it expects is for administrators; other agents see only the result
            'check' => array('type' => (string) $s['check_type'], 'target' => $thisstaff->isAdmin() ? (string) $s['check_target'] : '', 'expect' => $thisstaff->isAdmin() ? (string) $s['check_expect'] : '', 'auto' => (bool) $s['check_auto'],
                'ok' => $s['check_ok'] === null ? null : (bool) $s['check_ok'], 'msg' => $thisstaff->isAdmin() ? (string) $s['check_msg'] : '', 'last' => $s['check_last'] ? app_issue_dt($s['check_last']) : '',
                'autoDown' => (bool) ($s['check_auto'] && $s['auto_state']),
                'beatUrl' => $thisstaff->isAdmin() && $s['check_type'] == 'heartbeat' && $s['check_token'] ? Issue::baseUrl() . '/status.php?a=beat&t=' . $s['check_token'] : ''));
    app_json(array('rows' => $rows, 'admin' => (bool) $thisstaff->isAdmin(), 'states' => app_issue_labels(Issue::$states), 'checkTypes' => app_issue_labels(Issue::$checkTypes), 'csrf' => $ost->getCSRFToken()));
}

if ($route === 'issueservice') {
    app_issue_post();
    $in = app_body();
    $act = isset($in['action']) ? (string) $in['action'] : '';
    $sid = (int) (isset($in['id']) ? $in['id'] : 0);
    if ($act === 'check-run') {
        if (!Issue::getService($sid)) app_json(array('error' => 'service', 'message' => 'Unknown service'), 404);
        Issue::runCheck($sid);
        app_json(array('ok' => true));
    }
    app_issue_admin();
    if ($act === 'add') {
        $name = trim((string) (isset($in['name']) ? $in['name'] : ''));
        if ($name === '') app_json(array('error' => 'invalid', 'message' => __('A title is required')), 422);
        Issue::addService($name, trim((string) (isset($in['description']) ? $in['description'] : '')));
    } elseif (!Issue::getService($sid))
        app_json(array('error' => 'service', 'message' => 'Unknown service'), 404);
    elseif ($act === 'state') Issue::setServiceState($sid, isset($in['state']) ? (string) $in['state'] : '');
    elseif ($act === 'move') Issue::moveService($sid, (isset($in['dir']) ? $in['dir'] : '') === 'up' ? -1 : 1);
    elseif ($act === 'delete') Issue::deleteService($sid);
    elseif ($act === 'check-save') Issue::saveCheck($sid, isset($in['type']) ? (string) $in['type'] : '', isset($in['target']) ? (string) $in['target'] : '', isset($in['expect']) ? (string) $in['expect'] : '', !empty($in['auto']));
    else app_json(array('error' => 'action', 'message' => 'Unknown action'), 400);
    app_json(array('ok' => true));
}

// ---- agent directory: the agents of the departments this agent can see
if ($route === 'directory') {
    $agents = $thisstaff->getDeptAgents();
    $q = isset($_GET['q']) ? trim((string) $_GET['q']) : '';
    if ($q !== '') {
        if (is_numeric($q))
            $agents->filter(Q::any(array('phone__contains' => $q, 'phone_ext__contains' => $q, 'mobile__contains' => $q)));
        elseif (strpos($q, '@') && Validator::is_email($q))
            $agents->filter(array('email' => $q));
        else
            $agents->filter(Q::any(array('email__contains' => $q, 'lastname__contains' => $q, 'firstname__contains' => $q)));
    }
    $did = isset($_GET['did']) ? (int) $_GET['did'] : 0;
    if ($did) $agents->filter(array('dept' => $did));
    $sorts = array('name' => array('firstname', 'lastname'), 'email' => 'email', 'dept' => 'dept__name', 'phone' => 'phone', 'mobile' => 'mobile', 'ext' => 'phone_ext');
    if (in_array($cfg->getAgentNameFormat(), array('last', 'lastfirst', 'legal'), true)) $sorts['name'] = array('lastname', 'firstname');
    $sort = isset($_GET['sort'], $sorts[$_GET['sort']]) ? $_GET['sort'] : 'name';
    $desc = isset($_GET['dir']) && strtolower($_GET['dir']) === 'desc';
    foreach ((array) $sorts[$sort] as $col) $agents->order_by(($desc ? '-' : '') . $col);
    $total = $agents->count();
    $page = isset($_GET['p']) && is_numeric($_GET['p']) ? max(1, (int) $_GET['p']) : 1;
    $pageNav = new Pagenate($total, $page, PAGE_LIMIT);
    $pageNav->paginate($agents);
    $rows = array();
    foreach ($agents as $A)
        $rows[] = array('id' => (int) $A->staff_id, 'name' => (string) $A->getName(), 'dept' => (string) $A->dept, 'email' => (string) $A->email,
            'phone' => (string) Format::phone($A->phone), 'ext' => (string) $A->phone_ext, 'mobile' => (string) Format::phone($A->mobile));
    $depts = array();
    foreach ((array) $thisstaff->getDepartmentNames() as $id => $name) $depts[] = array('id' => (int) $id, 'name' => (string) $name);
    app_json(array('rows' => $rows, 'total' => (int) $total, 'page' => (int) $page, 'pageSize' => (int) PAGE_LIMIT, 'q' => $q, 'did' => $did,
        'sort' => $sort, 'dir' => $desc ? 'desc' : 'asc', 'depts' => $depts));
}

// ---- my profile
function app_profile_values($staff) {
    global $cfg;
    $avatar = $staff->getAvatar();
    $img = (string) $avatar;
    $bk = $staff->getAuthBackend();
    return array(
        'id' => (int) $staff->getId(), 'firstname' => (string) $staff->firstname, 'lastname' => (string) $staff->lastname, 'email' => (string) $staff->email,
        'phone' => (string) $staff->phone, 'phone_ext' => (string) $staff->phone_ext, 'mobile' => (string) $staff->mobile,
        'username' => (string) $staff->username, 'backend' => $bk ? (string) $bk->getName() : '', 'passwd' => !$bk || $bk->supportsPasswordChange(),
        'onvacation' => (bool) $staff->onvacation, 'signature' => Format::viewableImages((string) $staff->signature),
        'avatar' => preg_match('/src="([^"]+)"/', $img, $m) ? html_entity_decode($m[1]) : '', 'avatarChangeable' => (bool) $avatar->isChangeable(),
        'max_page_size' => (int) ($staff->max_page_size ?: $cfg->getPageSize()), 'auto_refresh_rate' => (int) $staff->auto_refresh_rate,
        'default_from_name' => (string) $staff->default_from_name, 'default_ticket_queue_id' => (int) $staff->default_ticket_queue_id,
        'thread_view_order' => (string) $staff->thread_view_order, 'default_signature_type' => (string) ($staff->default_signature_type ?: 'none'),
        'default_paper_size' => (string) ($staff->default_paper_size ?: 'none'), 'reply_redirect' => (string) $staff->reply_redirect,
        'img_att_view' => (string) $staff->img_att_view, 'editor_spacing' => (string) $staff->editor_spacing,
        'timezone' => (string) $staff->timezone, 'datetime_format' => (string) $staff->datetime_format, 'lang' => (string) $staff->lang, 'locale' => (string) $staff->locale,
    );
}

if ($route === 'profile') {
    $staff = Staff::lookup($thisstaff->getId());
    $queues = array();
    foreach (CustomQueue::queues()->filter(Q::any(array('flags__hasbit' => CustomQueue::FLAG_PUBLIC, 'staff_id' => $thisstaff->getId()))) as $qu)
        $queues[] = array('id' => (int) $qu->getId(), 'name' => (string) $qu->getFullName());
    require_once(INCLUDE_DIR.'class.export.php');
    $langs = array();
    if ($cfg->getSecondaryLanguages())
        foreach (Internationalization::getConfiguredSystemLanguages() as $l)
            $langs[] = array('code' => $l['code'], 'name' => (string) Internationalization::getLanguageDescription($l['code']));
    $locales = array();
    if (extension_loaded('intl'))
        foreach (Internationalization::allLocales() as $code => $name) $locales[] = array('code' => (string) $code, 'name' => (string) $name);
    $papers = array();
    foreach (Export::$paper_sizes as $v) $papers[] = array('value' => $v, 'label' => __($v));
    $zones = array();
    foreach (DateTimeZone::listIdentifiers() as $z) $zones[] = array('value' => $z, 'label' => str_replace('/', ' / ', $z));
    $notice = '';
    if ($thisstaff->forcePasswdChange()) $notice = sprintf(__('<b>Hi %s</b> - You must <a>change your password to continue</a>!'), $thisstaff->getFirstName());
    elseif ($thisstaff->onVacation()) $notice = sprintf(__("<b>Welcome back %s</b>! You are listed as 'on vacation' Please let your manager know that you are back."), $thisstaff->getFirstName());
    app_json(array('values' => app_profile_values($staff), 'queues' => $queues, 'langs' => $langs, 'locales' => $locales, 'papers' => $papers, 'zones' => $zones,
        'systemPageSize' => (int) $cfg->getPageSize(), 'hideStaffName' => (bool) $cfg->hideStaffName(), 'forcePasswd' => (bool) $thisstaff->forcePasswdChange(),
        'notice' => strip_tags($notice), 'csrf' => $ost->getCSRFToken()));
}

if ($route === 'profilesave') {
    if ($_SERVER['REQUEST_METHOD'] !== 'POST')
        app_json(array('error' => 'method', 'message' => 'POST required'), 405);
    $staff = Staff::lookup($thisstaff->getId());
    $in = app_body();
    // anything the form leaves out keeps its stored value
    $vars = array_merge(app_profile_values($staff), array('default_2fa' => (string) $staff->get2FABackendId()), $in);
    $vars['id'] = $staff->getId();
    $vars['signature'] = (string) (isset($in['signature']) ? $in['signature'] : $staff->signature);
    if (empty($vars['onvacation'])) unset($vars['onvacation']); else $vars['onvacation'] = 1;
    foreach (array('passwd1', 'cpasswd') as $k) unset($vars[$k]);
    $errors = array();
    if (!$staff->updateProfile($vars, $errors))
        app_json(array('error' => 'invalid', 'message' => app_org_error($errors, sprintf('%s %s', __('Profile update error.'), __('Correct any errors below and try again.'))), 'errors' => $errors), 422);
    app_json(array('ok' => true, 'values' => app_profile_values(Staff::lookup($thisstaff->getId()))));
}

if ($route === 'profilepasswd') {
    if ($_SERVER['REQUEST_METHOD'] !== 'POST')
        app_json(array('error' => 'method', 'message' => 'POST required'), 405);
    $in = app_body();
    $cur = (string) (isset($in['current']) ? $in['current'] : '');
    $p1 = (string) (isset($in['passwd1']) ? $in['passwd1'] : '');
    $p2 = (string) (isset($in['passwd2']) ? $in['passwd2'] : '');
    $errors = array();
    if ($cur === '') $errors['current'] = __('Current password is required');
    if ($p1 === '') $errors['passwd1'] = __('New password is required');
    elseif ($p1 !== $p2) $errors['passwd2'] = __('Passwords do not match');
    // the backend only checks the new password, so the current one is verified here (agents kept in osTicket's own table)
    $bk = $thisstaff->getAuthBackend();
    if (!$errors && (!$bk || $bk instanceof osTicketStaffAuthentication) && !$thisstaff->check_passwd($cur, false))
        $errors['current'] = __('Current password is incorrect');
    if (!$errors) {
        try {
            $thisstaff->setPassword($p1, $cur);
            if (!$thisstaff->save()) $errors['err'] = __('Password update failed:');
        } catch (BadPassword $ex) {
            $errors['passwd1'] = $ex->getMessage();
        } catch (PasswordUpdateFailed $ex) {
            $errors['err'] = __('Password update failed:') . ' ' . $ex->getMessage();
        }
    }
    if ($errors)
        app_json(array('error' => 'invalid', 'message' => reset($errors), 'errors' => $errors), 422);
    app_json(array('ok' => true));
}

if ($route === 'profileavatar') {
    if ($_SERVER['REQUEST_METHOD'] !== 'POST')
        app_json(array('error' => 'method', 'message' => 'POST required'), 405);
    $avatar = $thisstaff->getAvatar();
    if (!$avatar || !($code = $avatar->toggle()))
        app_json(array('error' => 'avatar', 'message' => 'Avatar cannot be changed'), 400);
    app_json(array('ok' => true, 'code' => $code, 'avatar' => preg_match('/src="([^"]+)"/', (string) $avatar, $m) ? html_entity_decode($m[1]) : ''));
}

// ---- dashboard: ticket activity, performance numbers and the statistics tables
function app_dash_report() {
    $start = isset($_GET['start']) ? trim((string) $_GET['start']) : '';
    if ($start !== '' && strtotime($start) === false) $start = '';
    return new OverviewReport($start, isset($_GET['period']) ? (string) $_GET['period'] : 'now');
}

if ($route === 'dashboard') {
    DashStats::limit($thisstaff->getDepts());
    $report = app_dash_report();
    $range = isset($_GET['range']) && in_array((int) $_GET['range'], array(7, 30, 90), true) ? (int) $_GET['range'] : 30;
    $plots = $report->getPlotData();
    $series = array();
    foreach ((array) $plots['plots'] as $name => $values)
        $series[(string) $name] = array_map('intval', (array) $values);
    $kpis = array();
    foreach (array('created' => __('Created'), 'closed' => __('Closed'), 'overdue' => __('Overdue'), 'reopened' => __('Reopened')) as $k => $label) {
        $vals = isset($series[__($k)]) ? $series[__($k)] : array();
        $kpis[] = array('key' => $k, 'label' => $label, 'total' => array_sum($vals), 'last' => $vals ? (int) end($vals) : 0, 'values' => $vals);
    }
    $groups = array();
    foreach ($report->enumTabularGroups() as $g => $desc) {
        $d = $report->getTabularData($g);
        $groups[] = array('key' => $g, 'label' => (string) $desc, 'columns' => array_map('strval', $d['columns']),
            'rows' => array_map(function ($r) { return array_map('strval', $r); }, $d['data']));
    }
    $dr = array();
    foreach ($report->getDateRange() as $date) {
        $date = new DateTime('@' . str_ireplace(array('FROM_UNIXTIME(', ')'), '', $date));
        $date->setTimeZone(new DateTimeZone($cfg->getTimezone()));
        $dr[] = $date->format('F j, Y');
        $tz = $date->format('e');
    }
    $periods = array();
    foreach (OverviewReport::$end_choices as $v => $d) $periods[] = array('value' => $v, 'label' => __($d));
    $days = array(__('Mon'), __('Tue'), __('Wed'), __('Thu'), __('Fri'), __('Sat'), __('Sun'));
    app_json(array(
        'start' => $report->start ? date('Y-m-d', strtotime($report->start)) : '', 'period' => $report->end, 'periods' => $periods, 'range' => $range,
        'span' => $dr[0] . ' - ' . $dr[1] . ' (' . Format::timezone($tz) . ')',
        'kpis' => $kpis, 'groups' => $groups, 'plot' => array('times' => array_map('intval', $plots['times']), 'series' => $series),
        'cur' => DashStats::metrics($range), 'prev' => DashStats::metrics($range, $range),
        'statuses' => array_map(function ($r) { return array('name' => __($r['name']), 'state' => $r['state'], 'n' => (int) $r['n']); }, DashStats::byStatus()),
        'weekday' => array_map(null, $days, DashStats::breachesByWeekday($range)),
        'sources' => array_map(function ($r) { return array('name' => __($r['name']), 'n' => (int) $r['n']); }, DashStats::bySource($range)),
        'agents' => array_map(function ($a) { return array('name' => (string) $a['name'], 'open' => (int) $a['open_n'], 'closed' => (int) $a['closed_n'], 'replies' => (int) $a['replies'], 'resp' => $a['resp'] === null ? null : (int) $a['resp']); }, DashStats::agents($range)),
    ));
}

if ($route === 'dashexport') {
    $report = app_dash_report();
    $data = $report->getTabularData(isset($_GET['group']) ? (string) $_GET['group'] : 'dept');
    if (!$data) app_json(array('error' => 'group', 'message' => 'Unknown group'), 404);
    $delimiter = ',';
    if (class_exists('NumberFormatter')) {
        $nf = NumberFormatter::create(Internationalization::getCurrentLocale(), NumberFormatter::DECIMAL);
        if ($nf->getSymbol(NumberFormatter::DECIMAL_SEPARATOR_SYMBOL) == ',') $delimiter = ';';
    }
    Http::download('stats-' . Format::slugify($_GET['group']) . '-' . date('Ymd') . '.csv', 'text/csv');
    $output = fopen('php://output', 'w');
    fputs($output, chr(0xEF) . chr(0xBB) . chr(0xBF));
    fputcsv($output, array_map(array('CsvExporter', 'escapeCell'), $data['columns']), $delimiter, '"', '');
    foreach ($data['data'] as $row)
        fputcsv($output, array_map(array('CsvExporter', 'escapeCell'), $row), $delimiter, '"', '');
    exit;
}

if ($route === 'relations') {
    $ticket = app_find_ticket(isset($_GET['id']) ? $_GET['id'] : 0);
    app_json(app_relations($ticket));
}

if ($route === 'people') {
    // requester change, collaborators, banlist, overdue flag
    if ($_SERVER['REQUEST_METHOD'] !== 'POST')
        app_json(array('error' => 'method', 'message' => 'POST required'), 405);
    $in = app_body();
    $ticket = app_find_ticket(isset($in['id']) ? $in['id'] : 0);
    $role = $ticket->getRole($thisstaff);
    $op = isset($in['op']) ? (string) $in['op'] : '';
    $denied = function ($msg) { app_json(array('error' => 'perm', 'message' => $msg), 403); };
    $fail = function ($msg) { app_json(array('error' => 'invalid', 'message' => $msg), 422); };
    $user = (!empty($in['userId'])) ? User::lookup((int) $in['userId']) : null;
    $errors = array();

    switch ($op) {
    case 'owner':
        if (!$role || !$role->hasPerm(Ticket::PERM_EDIT)) $denied(__('Permission Denied. You are not allowed to edit tickets'));
        if (!$user) $fail(__('Unknown user selected'));
        if (!$ticket->changeOwner($user)) $fail(sprintf('%s %s', __('Unable to change ticket ownership.'), __('Please try again!')));
        break;
    case 'addcc':
        if (!$role || !$role->hasPerm(Ticket::PERM_EDIT)) $denied(__('Permission Denied. You are not allowed to add collaborators'));
        if (!$user) $fail(__('Unknown user selected'));
        if (!($c = $ticket->addCollaborator($user, array(), $errors))) $fail(!empty($errors['err']) ? $errors['err'] : sprintf('%s %s', __('Unable to add collaborator.'), __('Please try again!')));
        $c->setFlag(Collaborator::FLAG_CC, true);
        $c->save();
        break;
    case 'delcc':
        if (!$role || !$role->hasPerm(Ticket::PERM_EDIT)) $denied(__('Permission Denied. You are not allowed to add collaborators'));
        $ticket->updateCollaborators(array('del' => array((int) (isset($in['collabId']) ? $in['collabId'] : 0))), $errors);
        break;
    case 'ban':
        if (!$thisstaff->hasPerm(Email::PERM_BANLIST)) $denied(__('Permission Denied. You are not allowed to ban emails'));
        if (BanList::includes($ticket->getEmail())) $fail(__('Email already in banlist'));
        if (!Banlist::add($ticket->getEmail(), $thisstaff->getName())) $fail(__('Unable to add the email to banlist'));
        break;
    case 'unban':
        if (!$thisstaff->hasPerm(Email::PERM_BANLIST)) $denied(__('Permission Denied. You are not allowed to remove emails from banlist.'));
        if (!Banlist::remove($ticket->getEmail())) $fail(__('Email is not in the banlist'));
        break;
    case 'overdue':
        $dept = $ticket->getDept();
        if (!$dept || !$dept->isManager($thisstaff)) $denied(__('Permission Denied. You are not allowed to flag tickets overdue'));
        if (!$ticket->markOverdue()) $fail(sprintf('%s %s', __('Problems marking the the ticket overdue.'), __('Please try again!')));
        $ticket->logActivity(__('Ticket Marked Overdue'), sprintf(__('Ticket flagged as overdue by %s'), $thisstaff->getName()));
        break;
    default:
        $fail(__('You must select action to perform'));
    }
    $ticket = Ticket::lookup($ticket->getId());
    app_json(array('ok' => true, 'ticket' => app_ticket_state($ticket)) + app_relations($ticket));
}

if ($route === 'merge') {
    // merge or link other tickets (by number) with this one, as the classic dialog does
    if ($_SERVER['REQUEST_METHOD'] !== 'POST')
        app_json(array('error' => 'method', 'message' => 'POST required'), 405);
    $in = app_body();
    $ticket = app_find_ticket(isset($in['id']) ? $in['id'] : 0);
    $mode = isset($in['mode']) ? (string) $in['mode'] : '';
    $numbers = array();
    foreach ((array) (isset($in['numbers']) ? $in['numbers'] : array()) as $n)
        if (trim((string) $n) !== '') $numbers[] = trim((string) $n);

    if ($mode === 'unlink') {
        if (!$ticket->checkStaffUnlinkPerm($thisstaff))
            app_json(array('error' => 'perm', 'message' => __('Permission denied')), 403);
        if (!Ticket::unlinkAuthorized(array($ticket->getId()), $thisstaff))
            app_json(array('error' => 'invalid', 'message' => __('Unable to manage ticket')), 422);
        app_json(array('ok' => true) + app_relations(Ticket::lookup($ticket->getId())));
    }
    if (!in_array($mode, array('combine', 'separate', 'link'), true) || !$numbers)
        app_json(array('error' => 'invalid', 'message' => __('Select at least one ticket')), 422);

    $opts = array(
        'tids' => array_merge(array($ticket->getNumber()), $numbers),
        'title' => $mode === 'link' ? 'link' : 'merge',
        'combine' => $mode === 'link' ? '2' : ($mode === 'combine' ? '1' : '0'),
        'participants' => !empty($in['participants']) ? 'all' : 'parent',
    );
    if (!empty($in['closeChildren'])) {
        $opts['childStatusId'] = (int) $in['closeChildren'];
    }
    if (!Ticket::merge($opts))
        app_json(array('error' => 'invalid', 'message' => __('Unable to manage ticket')), 422);
    app_json(array('ok' => true) + app_relations(Ticket::lookup($ticket->getId())));
}

// ---- the user directory
if (in_array($route, array('userlist', 'useract', 'useradd', 'userimport', 'orgs', 'user', 'userset', 'useraccount', 'userorg', 'usernote'), true)) {
    if (!$thisstaff->hasPerm(User::PERM_DIRECTORY))
        app_json(array('error' => 'perm', 'message' => __('Action denied. Contact admin for access')), 403);
}

function app_edited($obj, $key) {
    $type = array('type' => 'edited', 'key' => $key);
    Signal::send('object.edited', $obj, $type);
}

function app_user_query($search) {
    UserForm::ensureDynamicDataView();
    $users = User::objects()->annotate(array('ticket_count' => SqlAggregate::COUNT('tickets')));
    $search = trim((string) $search);
    if ($search !== '') {
        $filter = Q::any(array(
            'emails__address__contains' => $search,
            'name__contains' => $search,
            'org__name__contains' => $search,
        ));
        if (UserForm::getInstance()->getField('phone'))
            $filter->add(array('cdata__phone__contains' => $search));
        $users->filter($filter);
    }
    return $users;
}

function app_user_perms() {
    global $thisstaff, $cfg;
    return array(
        'create' => (bool) $thisstaff->hasPerm(User::PERM_CREATE),
        'edit' => (bool) $thisstaff->hasPerm(User::PERM_EDIT),
        'manage' => (bool) $thisstaff->hasPerm(User::PERM_MANAGE),
        'delete' => (bool) $thisstaff->hasPerm(User::PERM_DELETE),
        'registration' => $cfg->getClientRegistrationMode() != 'disabled',
    );
}

if ($route === 'userlist') {
    $q = isset($_GET['q']) ? $_GET['q'] : '';
    $users = app_user_query($q);
    $sortOptions = array('name' => 'name', 'email' => 'emails__address', 'status' => 'account__status', 'create' => 'created', 'update' => 'updated');
    $sort = (isset($_GET['sort']) && isset($sortOptions[$_GET['sort']])) ? $_GET['sort'] : 'name';
    $desc = isset($_GET['dir']) && strtolower($_GET['dir']) === 'desc';

    if (isset($_GET['export'])) {
        // the CSV file of everything the search matches
        require_once(INCLUDE_DIR.'class.export.php');
        if (!Export::saveUsers($users, __('users') . '-' . date('Ymd') . '.csv', 'csv'))
            app_json(array('error' => 'export', 'message' => __('Unable to dump query results.') . ' ' . __('Internal error occurred')), 500);
        exit;
    }

    $total = $users->count();
    $page = isset($_GET['p']) && is_numeric($_GET['p']) ? max(1, (int) $_GET['p']) : 1;
    $pageNav = new Pagenate($total, $page, PAGE_LIMIT);
    $pageNav->paginate($users);
    $users->values('id', 'name', 'default_email__address', 'account__id', 'account__status', 'created', 'updated');
    $users->order_by(($desc ? '-' : '') . $sortOptions[$sort]);

    $rows = array();
    foreach ($users as $U) {
        $name = $U['name'] ? (string) new UsersName($U['name']) : current(explode('@', (string) $U['default_email__address']));
        $locked = false;
        if ($U['account__id']) {
            $st = new UserAccountStatus($U['account__status']);
            $status = (string) $st;
            $locked = $st->isLocked();
        }
        else
            $status = __('Guest');
        $rows[] = array(
            'id' => (int) $U['id'], 'name' => $name, 'email' => (string) $U['default_email__address'],
            'status' => $status, 'locked' => $locked, 'registered' => (bool) $U['account__id'],
            'tickets' => (int) $U['ticket_count'],
            'created' => Format::date($U['created']), 'updated' => Format::datetime($U['updated']),
        );
    }
    app_json(array('rows' => $rows, 'total' => (int) $total, 'page' => (int) $page, 'pageSize' => (int) PAGE_LIMIT,
        'sort' => $sort, 'dir' => $desc ? 'desc' : 'asc', 'can' => app_user_perms(), 'csrf' => $ost->getCSRFToken()));
}

if ($route === 'orgs') {
    // organisations by name, for the "add to organisation" choice
    $q = trim((string) (isset($_GET['q']) ? $_GET['q'] : ''));
    $orgs = Organization::objects()->values_flat('id', 'name')->order_by('name')->limit(50);
    if ($q !== '') $orgs->filter(array('name__contains' => $q));
    $out = array();
    foreach ($orgs as $o) $out[] = array('id' => (int) $o[0], 'name' => (string) $o[1]);
    app_json(array('orgs' => $out));
}

if ($route === 'useract') {
    // bulk actions on the selected users, as the classic "More" menu does
    if ($_SERVER['REQUEST_METHOD'] !== 'POST')
        app_json(array('error' => 'method', 'message' => 'POST required'), 405);
    $in = app_body();
    $action = isset($in['action']) ? strtolower((string) $in['action']) : '';
    $need = array('lock' => User::PERM_MANAGE, 'unlock' => User::PERM_MANAGE, 'register' => User::PERM_MANAGE,
        'setorg' => User::PERM_EDIT, 'delete' => User::PERM_DELETE);
    if (isset($need[$action]) && !$thisstaff->hasPerm($need[$action]))
        app_json(array('error' => 'perm', 'message' => __('Action denied. Contact admin for access')), 403);
    $ids = array_values(array_filter(array_map('intval', (array) (isset($in['ids']) ? $in['ids'] : array()))));
    if (!$ids)
        app_json(array('error' => 'invalid', 'message' => sprintf(__('You must select at least %s.'), __('one end user'))), 422);
    if (!in_array($action, array('lock', 'unlock', 'reset', 'register', 'setorg', 'delete'), true))
        app_json(array('error' => 'invalid', 'message' => __('Unknown action')), 422);

    $org = null;
    if ($action === 'setorg' && !($org = Organization::lookup((int) (isset($in['orgId']) ? $in['orgId'] : 0))))
        app_json(array('error' => 'invalid', 'message' => __('Select an organization')), 422);

    $errors = array();
    $count = 0;
    foreach (User::objects()->filter(array('id__in' => $ids)) as $U) {
        switch ($action) {
        case 'lock':
            if (($acct = $U->getAccount()) && $acct->lock()) {
                app_edited($acct, 'locked-flag');
                $count++;
            }
            break;
        case 'unlock':
            if (($acct = $U->getAccount()) && $acct->unlock()) {
                app_edited($acct, 'unlocked-flag');
                $count++;
            }
            break;
        case 'reset':
            if (($acct = $U->getAccount()) && $acct->sendResetEmail()) {
                app_edited($acct, 'pwreset-sent');
                $count++;
            }
            break;
        case 'register':
            $acct = $U->getAccount();
            if (!$acct) $acct = UserAccount::register($U, array('sendemail' => false), $errors);
            if ($acct && $acct->getId() && $acct->sendConfirmEmail()) {
                app_edited($U, 'user-registered');
                $count++;
            }
            break;
        case 'setorg':
            if ($U->setOrganization($org)) {
                app_edited($U, 'user-org');
                $count++;
            }
            break;
        case 'delete':
            if (!empty($in['deleteTickets']) && !$U->deleteAllTickets()) {
                $errors['err'] = __('You do not have permission to delete a user with tickets!');
                break;
            }
            if ($U->delete()) $count++;
            break;
        }
    }
    if (!$count)
        app_json(array('error' => 'invalid', 'message' => !empty($errors['err']) ? $errors['err'] : __('Unable to manage any of the selected end users')), 422);
    app_json(array('ok' => true, 'done' => $count, 'failed' => count($ids) - $count));
}

if ($route === 'useradd') {
    if ($_SERVER['REQUEST_METHOD'] !== 'POST')
        app_json(array('error' => 'method', 'message' => 'POST required'), 405);
    if (!$thisstaff->hasPerm(User::PERM_CREATE))
        app_json(array('error' => 'perm', 'message' => __('Action denied. Contact admin for access')), 403);
    $in = app_body();
    $blank = UserForm::getUserForm()->getForm();
    $src = array();
    foreach ($blank->getFields() as $f) {
        $n = $f->get('name');
        if (in_array($n, array('name', 'email', 'phone', 'notes'), true) && isset($in[$n]))
            $src[$f->getFormName()] = trim((string) $in[$n]);
    }
    $form = UserForm::getUserForm()->getForm($src);
    if (!($user = User::fromForm($form))) {
        $msg = '';
        foreach ($form->errors() as $e) { $msg = is_array($e) ? reset($e) : $e; if ($msg) break; }
        app_json(array('error' => 'invalid', 'message' => $msg ?: sprintf('%s %s', sprintf(__('Unable to add %s.'), __('this end user')), __('Correct any errors below and try again.'))), 422);
    }
    app_json(array('ok' => true, 'id' => (int) $user->getId(), 'name' => (string) $user->getName()));
}

if ($route === 'userimport') {
    // a pasted list ("name, email" per line) or a CSV file
    if ($_SERVER['REQUEST_METHOD'] !== 'POST')
        app_json(array('error' => 'method', 'message' => 'POST required'), 405);
    if (!$thisstaff->hasPerm(User::PERM_CREATE))
        app_json(array('error' => 'perm', 'message' => __('Action denied. Contact admin for access')), 403);
    $in = app_body();
    if (!empty($_FILES['import']['tmp_name']))
        $status = User::importFromPost($_FILES['import']);
    elseif (isset($in['pasted']) && trim($in['pasted']) !== '')
        $status = User::importFromPost((string) $in['pasted']);
    else
        app_json(array('error' => 'invalid', 'message' => __('Paste a list of users or choose a CSV file')), 422);
    if (!is_numeric($status))
        app_json(array('error' => 'invalid', 'message' => (string) $status), 422);
    app_json(array('ok' => true, 'count' => (int) $status));
}

// ---- one user: profile, account, organisation, tickets and notes
// a just-saved row holds NOW() as an unevaluated SQL function, so show the present moment then
function app_when($d) {
    return Format::datetime(is_object($d) ? time() : $d);
}

function app_user_page($user) {
    global $thisstaff, $cfg;
    $acct = $user->getAccount();
    $org = $user->getOrganization();

    $groups = array();
    foreach ($user->getDynamicData() as $entry) {
        $entry->addMissingFields();
        if (!($form = $entry->getDynamicForm()) || $form->get('type') !== 'U') continue;
        $list = array();
        foreach ($entry->getFields() as $f) {
            if (!$f->isVisibleToStaff()) continue;
            $info = app_field_info(null, $f, $f->get('id'), $f->getAnswer());
            // the name and the e-mail address live on the user, not in the form answers
            if ($f->get('name') === 'name') $info['value'] = $info['display'] = (string) $user->getName()->getOriginal();
            elseif ($f->get('name') === 'email') $info['value'] = $info['display'] = (string) $user->getEmail();
            $list[] = $info;
        }
        if ($list) $groups[] = array('title' => (string) $entry->getTitle(), 'fields' => $list);
    }

    $account = null;
    if ($acct) {
        $st = new UserAccountStatus($acct->get('status'));
        $account = array(
            'username' => (string) $acct->get('username'),
            'confirmed' => (bool) $st->isConfirmed(),
            'locked' => (bool) $st->isLocked(),
            'pwreset' => (bool) $st->check(UserAccountStatus::REQUIRE_PASSWD_RESET),
            'forbidPw' => (bool) $st->check(UserAccountStatus::FORBID_PASSWD_RESET),
        );
    }

    $tickets = array();
    $tq = Ticket::objects()->filter(array('user_id' => $user->getId()))
        ->values_flat('ticket_id', 'number', 'cdata__subject', 'status__name', 'status__state', 'dept__name', 'created', 'lastupdate')
        ->order_by('-created')->limit(200);
    foreach ($tq as $r)
        $tickets[] = array('id' => (int) $r[0], 'number' => (string) $r[1], 'subject' => (string) $r[2], 'status' => (string) $r[3],
            'state' => (string) $r[4], 'department' => (string) $r[5], 'created' => Format::date($r[6]), 'updated' => Format::datetime($r[7]));

    $notes = array();
    foreach (QuickNote::forUser($user) as $n)
        $notes[] = array('id' => (int) $n->id, 'poster' => ($s = $n->getStaff()) ? (string) $s->getName() : '', 'body' => (string) $n->display(), 'when' => $n->getFormattedTime());

    $avatar = null;
    try { if ($cfg->isAvatarsEnabled()) $avatar = $user->getAvatar(64)->getUrl(64); } catch (Throwable $e) {}

    return array(
        'id' => (int) $user->getId(), 'name' => (string) $user->getName(), 'email' => (string) $user->getEmail(),
        'org' => $org ? array('id' => (int) $org->getId(), 'name' => (string) $org->getName()) : null,
        'status' => $acct ? (string) $acct->getStatus() : (string) $user->getAccountStatus(), 'avatar' => $avatar,
        'created' => app_when($user->getCreateDate()), 'updated' => app_when($user->getUpdateDate()),
        'groups' => $groups, 'account' => $account, 'tickets' => $tickets, 'notes' => $notes,
        'can' => app_user_perms() + array('note' => (bool) $thisstaff->hasPerm(User::PERM_EDIT)),
        'csrf' => $GLOBALS['ost']->getCSRFToken(),
    );
}

function app_find_user($id) {
    $user = $id ? User::lookup((int) $id) : null;
    if (!$user)
        app_json(array('error' => 'user', 'message' => sprintf(__('%s: Unknown or invalid'), _N('end user', 'end users', 1))), 404);
    return $user;
}

if ($route === 'user') {
    app_json(app_user_page(app_find_user(isset($_GET['id']) ? $_GET['id'] : 0)));
}

if ($route === 'userset') {
    // save the profile: every editable field comes in as {fieldId: value}
    if ($_SERVER['REQUEST_METHOD'] !== 'POST')
        app_json(array('error' => 'method', 'message' => 'POST required'), 405);
    if (!$thisstaff->hasPerm(User::PERM_EDIT))
        app_json(array('error' => 'perm', 'message' => __('Action denied. Contact admin for access')), 403);
    $in = app_body();
    $user = app_find_user(isset($in['id']) ? $in['id'] : 0);
    $values = (array) (isset($in['values']) ? $in['values'] : array());
    $src = array();
    foreach ($user->getDynamicData() as $entry) {
        $entry->addMissingFields();
        foreach ($entry->getFields() as $f) {
            $k = (string) $f->get('id');
            if (!array_key_exists($k, $values)) continue;
            $v = $values[$k];
            $v = (app_field_kind($f) === 'bool') ? ($v ? array($f->get('id')) : array()) : $v;
            // the widget looks for its value under the form name, the field name or the id
            foreach ($f->getFormNames() as $nm)
                $src[$nm] = $v;
        }
    }
    $errors = array();
    if (!$user->updateInfo($src, $errors, true)) {
        if (isset($_GET['debug'])) app_json(array('errors' => $errors, 'src' => $src));
        $msg = '';
        foreach ($errors as $e) { $msg = is_array($e) ? reset($e) : $e; if ($msg) break; }
        app_json(array('error' => 'invalid', 'message' => $msg ?: sprintf('%s %s', sprintf(__('Unable to update %s.'), __('this end user')), __('Correct any errors below and try again.'))), 422);
    }
    app_json(app_user_page(User::lookup($user->getId())));
}

if ($route === 'useraccount') {
    if ($_SERVER['REQUEST_METHOD'] !== 'POST')
        app_json(array('error' => 'method', 'message' => 'POST required'), 405);
    $in = app_body();
    $user = app_find_user(isset($in['id']) ? $in['id'] : 0);
    $op = isset($in['op']) ? (string) $in['op'] : '';
    $fail = function ($m, $code = 422) { app_json(array('error' => 'invalid', 'message' => $m), $code); };
    $acct = $user->getAccount();
    $errors = array();

    if ($op === 'reset' || $op === 'activation') {
        if (!$acct) $fail(sprintf(__('%s: Unknown or invalid'), __('end user account')));
        if ($op === 'reset' ? !$acct->sendResetEmail() : ($acct->isConfirmed() || !$acct->sendConfirmEmail()))
            $fail(sprintf('%s - %s', $op === 'reset' ? __('Unable to send account password reset email') : __('Unable to send account activation email'), __('Please try again!')));
    }
    else {
        if (!$thisstaff->hasPerm(User::PERM_MANAGE))
            app_json(array('error' => 'perm', 'message' => __('Action denied. Contact admin for access')), 403);
        if ($op === 'register') {
            if ($acct) $fail(__('This user already has an account'));
            $acct = UserAccount::register($user, array('sendemail' => false), $errors);
            if (!$acct || !$acct->getId() || !$acct->sendConfirmEmail())
                $fail(!empty($errors['err']) ? $errors['err'] : __('Unable to send one or more account activation emails. Please try again.'));
        }
        elseif ($op === 'update') {
            if (!$acct) $fail(sprintf(__('%s: Unknown or invalid'), __('end user account')));
            $vars = array(
                'username' => isset($in['username']) ? trim($in['username']) : '',
                'timezone' => $acct->get('timezone'),
                'passwd1' => isset($in['password']) ? (string) $in['password'] : '',
                'passwd2' => isset($in['password']) ? (string) $in['password'] : '',
                'locked-flag' => !empty($in['locked']), 'pwreset-flag' => !empty($in['pwreset']), 'forbid-pwchange-flag' => !empty($in['forbidPw']),
            );
            if (!$acct->update($vars, $errors)) {
                $m = '';
                foreach ($errors as $e) { $m = is_array($e) ? reset($e) : $e; if ($m) break; }
                $fail($m ?: __('Unable to update user account information'));
            }
        }
        else
            $fail(__('You must select action to perform'));
    }
    app_json(app_user_page(User::lookup($user->getId())));
}

if ($route === 'userorg') {
    if ($_SERVER['REQUEST_METHOD'] !== 'POST')
        app_json(array('error' => 'method', 'message' => 'POST required'), 405);
    if (!$thisstaff->hasPerm(User::PERM_EDIT))
        app_json(array('error' => 'perm', 'message' => __('Action denied. Contact admin for access')), 403);
    $in = app_body();
    $user = app_find_user(isset($in['id']) ? $in['id'] : 0);
    $orgId = (int) (isset($in['orgId']) ? $in['orgId'] : 0);
    $org = $orgId ? Organization::lookup($orgId) : null;
    if ($orgId && !$org)
        app_json(array('error' => 'invalid', 'message' => __('Select an organization')), 422);
    $user->set('org_id', $org ? $org->getId() : 0);
    $user->save();
    app_json(app_user_page(User::lookup($user->getId())));
}

if ($route === 'usernote') {
    if ($_SERVER['REQUEST_METHOD'] !== 'POST')
        app_json(array('error' => 'method', 'message' => 'POST required'), 405);
    if (!$thisstaff->hasPerm(User::PERM_EDIT))
        app_json(array('error' => 'perm', 'message' => __('Action denied. Contact admin for access')), 403);
    $in = app_body();
    $user = app_find_user(isset($in['id']) ? $in['id'] : 0);
    $text = isset($in['note']) ? trim((string) $in['note']) : '';
    if ($text === '')
        app_json(array('error' => 'invalid', 'message' => __('Write a note first')), 422);
    $note = new QuickNote(array('staff_id' => $thisstaff->getId(), 'body' => Format::sanitize($text),
        'created' => new SqlFunction('NOW'), 'ext_id' => 'U' . $user->getId()));
    if (!$note->save(true))
        app_json(array('error' => 'invalid', 'message' => __('Unable to create new note')), 500);
    app_json(app_user_page($user));
}

// ---- organisations
function app_org_perms() {
    global $thisstaff;
    return array(
        'create' => (bool) $thisstaff->hasPerm(Organization::PERM_CREATE),
        'edit' => (bool) $thisstaff->hasPerm(Organization::PERM_EDIT),
        'delete' => (bool) $thisstaff->hasPerm(Organization::PERM_DELETE),
        'addUser' => (bool) $thisstaff->hasPerm(User::PERM_EDIT),
    );
}

function app_org_fields($entries, $canEdit, $org = null) {
    $groups = array();
    foreach ($entries as $entry) {
        $entry->addMissingFields();
        if (!($form = $entry->getDynamicForm()) || $form->get('type') !== 'O') continue;
        $list = array();
        foreach ($entry->getFields() as $f) {
            if (!$f->isVisibleToStaff()) continue;
            $info = app_field_info(null, $f, $f->get('id'), $f->getAnswer());
            $info['editable'] = $canEdit && (!method_exists($f, 'isEditableToStaff') || $f->isEditableToStaff());
            // the name lives on the organization itself
            if ($org && $f->get('name') === 'name') $info['value'] = $info['display'] = (string) $org->getName();
            $list[] = $info;
        }
        if ($list) $groups[] = array('title' => (string) $entry->getTitle(), 'fields' => $list);
    }
    return $groups;
}

function app_org_source($entries, $values) {
    // the widgets look for their value under the form name, the field name or the id
    $src = array();
    foreach ($entries as $entry) {
        $entry->addMissingFields();
        foreach ($entry->getFields() as $f) {
            $k = (string) $f->get('id');
            if (!array_key_exists($k, $values)) continue;
            $v = $values[$k];
            $v = (app_field_kind($f) === 'bool') ? ($v ? array($f->get('id')) : array()) : $v;
            foreach ($f->getFormNames() as $nm) $src[$nm] = $v;
        }
    }
    return $src;
}

function app_org_error($errors, $fallback) {
    foreach ((array) $errors as $e) { $m = is_array($e) ? reset($e) : $e; if ($m) return (string) $m; }
    return $fallback;
}

function app_find_org($id) {
    $org = $id ? Organization::lookup((int) $id) : null;
    if (!$org)
        app_json(array('error' => 'org', 'message' => sprintf(__('%s: Unknown or invalid'), __('organization'))), 404);
    return $org;
}

function app_org_page($org) {
    global $thisstaff;
    $can = app_org_perms();
    $mgr = $org->getAccountManager();
    $members = array();
    foreach ($org->allMembers() as $u)
        $members[] = array('id' => (int) $u->getId(), 'name' => (string) $u->getName(), 'email' => (string) $u->getEmail(), 'primary' => (bool) $u->isPrimaryContact());

    $tickets = array();
    $tq = Ticket::objects()->filter(array('user__org_id' => $org->getId()))
        ->values_flat('ticket_id', 'number', 'cdata__subject', 'status__name', 'dept__name', 'created', 'lastupdate', 'user__name')
        ->order_by('-created')->limit(200);
    foreach ($tq as $r)
        $tickets[] = array('id' => (int) $r[0], 'number' => (string) $r[1], 'subject' => (string) $r[2], 'status' => (string) $r[3],
            'department' => (string) $r[4], 'created' => Format::date($r[5]), 'updated' => Format::datetime($r[6]), 'user' => (string) $r[7]);

    $notes = array();
    foreach (QuickNote::forOrganization($org) as $n)
        $notes[] = array('id' => (int) $n->id, 'poster' => ($st = $n->getStaff()) ? (string) $st->getName() : '', 'body' => (string) $n->display(), 'when' => $n->getFormattedTime());

    $agents = array(); $teams = array();
    foreach ((array) Staff::getStaffMembers(array('available' => true, 'staff' => $thisstaff)) as $id => $name) $agents[] = array('key' => 's' . $id, 'name' => (string) $name);
    foreach ((array) Team::getActiveTeams() as $id => $name) $teams[] = array('key' => 't' . $id, 'name' => (string) $name);

    return array(
        'id' => (int) $org->getId(), 'name' => (string) $org->getName(),
        'manager' => $mgr ? (string) $mgr->getName() : '', 'managerKey' => (string) $org->getAccountManagerId(),
        'domain' => (string) $org->get('domain'),
        'collabAll' => (bool) $org->autoAddMembersAsCollabs(), 'collabPrimary' => (bool) $org->autoAddPrimaryContactsAsCollabs(),
        'assignManager' => (bool) $org->autoAssignAccountManager(),
        'sharing' => $org->shareWithEverybody() ? 'sharing-all' : ($org->shareWithPrimaryContacts() ? 'sharing-primary' : ''),
        'created' => app_when($org->getCreateDate()), 'updated' => app_when($org->getUpdateDate()),
        'groups' => app_org_fields($org->getDynamicData(), $can['edit'], $org),
        'members' => $members, 'tickets' => $tickets, 'notes' => $notes,
        'agents' => $agents, 'teams' => $teams, 'can' => $can,
        'csrf' => $GLOBALS['ost']->getCSRFToken(),
    );
}

if (in_array($route, array('orglist', 'orgact', 'orgnew', 'orgadd', 'org', 'orgset', 'orgusers', 'orgnote'), true)) {
    if (!$thisstaff->hasPerm(User::PERM_DIRECTORY))
        app_json(array('error' => 'perm', 'message' => __('Action denied. Contact admin for access')), 403);
    require_once(INCLUDE_DIR.'class.organization.php');
}

if ($route === 'orglist') {
    OrganizationForm::ensureDynamicDataView();
    $orgs = Organization::objects()->annotate(array('user_count' => SqlAggregate::COUNT('users')));
    $q = trim((string) (isset($_GET['q']) ? $_GET['q'] : ''));
    if ($q !== '') $orgs->filter(array('name__contains' => $q));
    $keys = array('name' => 'name', 'users' => 'user_count', 'create' => 'created', 'update' => 'updated');
    $sort = isset($_GET['sort'], $keys[$_GET['sort']]) ? $_GET['sort'] : 'name';
    $dir = (isset($_GET['dir']) && $_GET['dir'] === 'desc') ? 'desc' : 'asc';
    $total = $orgs->count();
    $page = (isset($_GET['p']) && is_numeric($_GET['p']) && $_GET['p'] > 0) ? (int) $_GET['p'] : 1;
    $pn = new Pagenate($total, $page, PAGE_LIMIT);
    $pn->paginate($orgs);
    $orgs->order_by(($dir === 'desc' ? '-' : '') . $keys[$sort]);
    $rows = array();
    foreach ($orgs as $o)
        $rows[] = array('id' => (int) $o->getId(), 'name' => (string) $o->getName(), 'users' => (int) $o->user_count,
            'created' => Format::date($o->getCreateDate()), 'updated' => Format::datetime($o->getUpdateDate()));
    app_json(array('rows' => $rows, 'total' => (int) $total, 'page' => $page, 'pageSize' => (int) PAGE_LIMIT, 'sort' => $sort, 'dir' => $dir,
        'can' => app_org_perms(), 'csrf' => $GLOBALS['ost']->getCSRFToken()));
}

if ($route === 'orgnew') {
    $form = OrganizationForm::getDefaultForm()->instanciate();
    app_json(array('groups' => app_org_fields(array($form), true)));
}

if ($route === 'orgadd') {
    if ($_SERVER['REQUEST_METHOD'] !== 'POST')
        app_json(array('error' => 'method', 'message' => 'POST required'), 405);
    if (!app_org_perms()['create'])
        app_json(array('error' => 'perm', 'message' => __('Action denied. Contact admin for access')), 403);
    $in = app_body();
    $entry = OrganizationForm::getDefaultForm()->instanciate();
    $entries = array($entry);
    $form = $entry->getForm(app_org_source($entries, (array) (isset($in['values']) ? $in['values'] : array())));
    $org = Organization::fromForm($form);
    if (!$org) {
        $errs = array();
        foreach ($form->errors() as $e) $errs[] = $e;
        app_json(array('error' => 'invalid', 'message' => app_org_error($errs, sprintf('%s - %s', __('Error adding organization'), __('Please try again!')))), 422);
    }
    app_json(array('ok' => true, 'id' => (int) $org->getId()));
}

if ($route === 'orgact') {
    if ($_SERVER['REQUEST_METHOD'] !== 'POST')
        app_json(array('error' => 'method', 'message' => 'POST required'), 405);
    if (!app_org_perms()['delete'])
        app_json(array('error' => 'perm', 'message' => __('Action denied. Contact admin for access')), 403);
    $in = app_body();
    $ids = array_filter(array_map('intval', (array) (isset($in['ids']) ? $in['ids'] : array())));
    if (!$ids || (isset($in['action']) ? $in['action'] : '') !== 'delete')
        app_json(array('error' => 'invalid', 'message' => sprintf(__('You must select at least %s.'), __('one organization'))), 422);
    $done = 0;
    foreach (Organization::objects()->filter(array('id__in' => $ids)) as $o)
        if ($o->delete()) $done++;
    app_json(array('ok' => $done > 0, 'done' => $done, 'failed' => count($ids) - $done));
}

if ($route === 'org') {
    app_json(app_org_page(app_find_org(isset($_GET['id']) ? $_GET['id'] : 0)));
}

if ($route === 'orgset') {
    if ($_SERVER['REQUEST_METHOD'] !== 'POST')
        app_json(array('error' => 'method', 'message' => 'POST required'), 405);
    if (!app_org_perms()['edit'])
        app_json(array('error' => 'perm', 'message' => __('Action denied. Contact admin for access')), 403);
    $in = app_body();
    $org = app_find_org(isset($in['id']) ? $in['id'] : 0);
    $vars = app_org_source($org->getDynamicData(), (array) (isset($in['values']) ? $in['values'] : array()));
    $vars['domain'] = isset($in['domain']) ? trim((string) $in['domain']) : (string) $org->get('domain');
    $vars['manager'] = isset($in['manager']) ? (string) $in['manager'] : (string) $org->getAccountManagerId();
    foreach (array('collabAll' => 'collab-all-flag', 'collabPrimary' => 'collab-pc-flag', 'assignManager' => 'assign-am-flag') as $k => $v)
        $vars[$v] = isset($in[$k]) ? !empty($in[$k]) : false;
    $vars['sharing'] = isset($in['sharing']) ? (string) $in['sharing'] : '';
    // the primary contacts are the members flagged on the page
    $contacts = array();
    foreach ((array) (isset($in['contacts']) ? $in['contacts'] : array()) as $c) $contacts[] = (int) $c;
    $vars['contacts'] = $contacts;
    // validation reads each entry's source, which the classic page gets from $_POST
    foreach ($org->getForms($vars) as $e) $e->setSource($vars);
    $errors = array();
    if (!$org->updateProfile($vars, $errors))
        app_json(array('error' => 'invalid', 'message' => app_org_error($errors, sprintf(__('Unable to update %s.'), __('this organization')))), 422);
    app_json(app_org_page(Organization::lookup($org->getId())));
}

if ($route === 'orgusers') {
    if ($_SERVER['REQUEST_METHOD'] !== 'POST')
        app_json(array('error' => 'method', 'message' => 'POST required'), 405);
    if (!app_org_perms()['addUser'])
        app_json(array('error' => 'perm', 'message' => __('Action denied. Contact admin for access')), 403);
    $in = app_body();
    $org = app_find_org(isset($in['id']) ? $in['id'] : 0);
    $op = isset($in['op']) ? $in['op'] : '';
    if ($op === 'add') {
        $u = User::lookup((int) (isset($in['userId']) ? $in['userId'] : 0));
        if (!$u) app_json(array('error' => 'invalid', 'message' => __('Unknown user selected')), 422);
        if ($u->getOrgId() == $org->getId())
            app_json(array('error' => 'invalid', 'message' => sprintf(__('%s already belongs to the organization'), $u->getName())), 422);
        if (!$u->setOrganization($org))
            app_json(array('error' => 'invalid', 'message' => sprintf('%s - %s', __('Unable to add user to the organization'), __('Please try again!'))), 422);
    }
    elseif ($op === 'remove') {
        $ids = array_filter(array_map('intval', (array) (isset($in['userIds']) ? $in['userIds'] : array())));
        if (!$ids) app_json(array('error' => 'invalid', 'message' => sprintf(__('You must select at least %s.'), __('one end user'))), 422);
        foreach ($ids as $uid)
            if (($u = User::lookup($uid)) && $u->getOrgId() == $org->getId()) $org->removeUser($u);
    }
    else
        app_json(array('error' => 'invalid', 'message' => __('Unknown action')), 422);
    app_json(app_org_page(Organization::lookup($org->getId())));
}

if ($route === 'orgnote') {
    if ($_SERVER['REQUEST_METHOD'] !== 'POST')
        app_json(array('error' => 'method', 'message' => 'POST required'), 405);
    if (!app_org_perms()['edit'])
        app_json(array('error' => 'perm', 'message' => __('Action denied. Contact admin for access')), 403);
    $in = app_body();
    $org = app_find_org(isset($in['id']) ? $in['id'] : 0);
    $text = isset($in['note']) ? trim((string) $in['note']) : '';
    if ($text === '') app_json(array('error' => 'invalid', 'message' => __('Write a note first')), 422);
    $note = new QuickNote(array('staff_id' => $thisstaff->getId(), 'body' => Format::sanitize($text),
        'created' => new SqlFunction('NOW'), 'ext_id' => 'O' . $org->getId()));
    if (!$note->save(true))
        app_json(array('error' => 'invalid', 'message' => __('Unable to create new note')), 500);
    app_json(app_org_page($org));
}

// the fields a help topic adds to the new-ticket form: its own forms, and custom fields of the ticket form
if ($route === 'topicform') {
    if (!$thisstaff->hasPerm(Ticket::PERM_CREATE, false))
        app_json(array('error' => 'perm', 'message' => __('You do not have permission to create tickets')), 403);
    $core = array('email', 'name', 'subject', 'message', 'priority');
    $forms = array();
    $topic = !empty($_GET['id']) ? Topic::lookup((int) $_GET['id']) : null;
    $dfs = $topic ? $topic->getForms() : array(TicketForm::getInstance());
    if ($topic && !$dfs) $dfs = array();
    // the ticket form is always part of a new ticket
    $hasT = false;
    foreach ($dfs as $df) if ($df->get('type') == 'T') $hasT = true;
    $list = array();
    if (!$hasT) $list[] = TicketForm::objects()->one();
    foreach ($dfs as $df) $list[] = $df;
    foreach ($list as $df) {
        if (!$df) continue;
        $fields = array();
        foreach ($df->getFields() as $f) {
            if ($df->get('type') == 'T' && in_array($f->get('name'), $core, true)) continue;
            if (!$f->isEnabled() || !$f->isVisibleToStaff() || !$f->isEditableToStaff()) continue;
            $info = app_field_info(null, $f, $f->get('id'), null);
            $info['editable'] = true;
            if ($f->get('name') === 'duedate') continue;
            $fields[] = $info;
        }
        if ($fields) $forms[] = array('title' => (string) $df->getTitle(), 'fields' => $fields);
    }
    app_json(array('groups' => $forms));
}

if ($route === 'createopts') {
    if (!$thisstaff->hasPerm(Ticket::PERM_CREATE, false))
        app_json(array('error' => 'perm', 'message' => __('You do not have permission to create tickets')), 403);
    $topics = array();
    foreach (Topic::getHelpTopics(false, false) as $id => $name)
        $topics[] = array('id' => (int) $id, 'name' => (string) $name);
    $prios = array();
    foreach (Priority::getPriorities() as $id => $name)
        $prios[] = array('id' => (int) $id, 'name' => (string) $name);
    $sources = array();
    foreach (Ticket::getSources() as $k => $v)
        $sources[] = array('key' => (string) $k, 'name' => (string) $v);
    $depts = array();
    foreach (Dept::getDepartments(array('activeonly' => true)) as $id => $name)
        $depts[] = array('id' => (int) $id, 'name' => (string) $name);
    app_json(array(
        'topics' => $topics, 'priorities' => $prios, 'sources' => $sources, 'depts' => $depts,
        'defaults' => array(
            'topicId' => (int) $cfg->getDefaultTopicId(),
            'priority' => (int) $cfg->getDefaultPriorityId(),
            'source' => 'Phone',
        ),
        'richText' => (bool) $cfg->isRichTextEnabled(),
        'canAssign' => (bool) $thisstaff->hasPerm(Ticket::PERM_ASSIGN, false),
        'csrf' => $ost->getCSRFToken(),
    ));
}

if ($route === 'users') {
    // requester look-up while typing: known users by name or e-mail
    $q = trim((string) (isset($_GET['q']) ? $_GET['q'] : ''));
    $out = array();
    // the same agents who may open a ticket or browse the user directory may look users up
    $may = $thisstaff->hasPerm(Ticket::PERM_CREATE, false) || $thisstaff->hasPerm(User::PERM_DIRECTORY);
    if ($may && strlen(Format::searchable($q)) >= 2) {
        $q = Format::sanitize($q);
        $users = User::objects()
            ->values_flat('id', 'name', 'default_email__address')
            ->filter(Q::any(array('name__contains' => $q, 'emails__address__contains' => $q)))
            ->distinct('id')
            ->limit(8);
        foreach ($users as $u)
            $out[] = array('id' => (int) $u[0], 'name' => (string) $u[1], 'email' => (string) $u[2]);
    }
    app_json(array('users' => $out));
}

if ($route === 'create') {
    // a new ticket opened by an agent, through osTicket's own Ticket::open()
    if ($_SERVER['REQUEST_METHOD'] !== 'POST')
        app_json(array('error' => 'method', 'message' => 'POST required'), 405);
    if (!$thisstaff->hasPerm(Ticket::PERM_CREATE, false))
        app_json(array('error' => 'perm', 'message' => sprintf('%s %s', sprintf(__('You do not have permission %s'), __('to create tickets')), __('Contact admin for such access'))), 403);
    $in = app_body();
    $errors = array();

    $str = function ($k) use ($in) { return isset($in[$k]) ? trim((string) $in[$k]) : ''; };
    $vars = array(
        'uid' => 0, 'email' => $str('email'), 'name' => $str('name'),
        'topicId' => (int) $str('topicId'), 'source' => $str('source') ?: 'Phone',
        'subject' => $str('subject'), 'priority' => (int) $str('priority'),
        'reply-to' => !empty($in['notify']) ? 'all' : 'none',
    );
    if (!empty($in['uid']) && ($u = User::lookup((int) $in['uid']))) {
        $vars['uid'] = (int) $u->getId();
        $vars['email'] = (string) $u->getEmail();
        $vars['name'] = (string) $u->getName();
    }
    if (!empty($in['deptId'])) $vars['deptId'] = (int) $in['deptId'];
    // "staff:3" / "team:2" in the app, "s3" / "t2" in osTicket
    if (preg_match('/^(staff|team):(\d+)$/', $str('assignee'), $m))
        $vars['assignId'] = ($m[1] === 'staff' ? 's' : 't') . $m[2];

    // custom fields of the ticket and of the help topic come in as {fieldId: value}; the form widgets look values up by id
    foreach ((array) (isset($in['fields']) ? $in['fields'] : array()) as $fid => $val) {
        if (!ctype_digit((string) $fid)) continue;
        $df = DynamicFormField::lookup((int) $fid);
        $impl = $df ? $df->getImpl() : null;
        if ($impl && app_field_kind($impl) === 'bool') $val = $val ? array((int) $fid) : array();
        $vars[(string) $fid] = $val;
    }
    if ($str('duedate') !== '') $vars['duedate'] = $str('duedate');

    $html = $str('html');
    // the message field takes the text as the classic form posts it: HTML with rich text on, plain text otherwise
    $vars['message'] = ($html !== '' && $cfg->isRichTextEnabled()) ? $html : $str('text');
    if ($str('note') !== '')
        $vars['note'] = $str('note');
    $vars['response'] = '';

    $upErrors = array();
    $files = app_uploads($upErrors);
    if ($upErrors)
        app_json(array('error' => 'invalid', 'message' => reset($upErrors), 'errors' => $upErrors), 422);

    $ticket = Ticket::open($vars, $errors);
    if ($ticket && $files) {
        // the files belong to the first message, as when a customer attaches them
        if (($entry = ThreadEntry::lookup($ticket->getLastMsgId()))) {
            $stored = array();
            foreach ($files as $f)
                if (($AF = AttachmentFile::create($f)))
                    $stored[] = array('id' => $AF->getId(), 'file' => $AF, 'name' => $f['name'], 'inline' => false);
            $entry->createAttachments($stored);
        }
    }
    if (!$ticket) {
        $msg = !empty($errors['err']) ? $errors['err'] : sprintf('%s %s', __('Unable to create the ticket.'), __('Correct any errors below and try again.'));
        app_json(array('error' => 'invalid', 'message' => $msg, 'errors' => $errors), 422);
    }
    app_json(array('ok' => true, 'id' => (int) $ticket->getId(), 'number' => (string) $ticket->getNumber()));
}

if ($route === 'depts') {
    // departments a ticket can be transferred to
    $out = array();
    foreach (Dept::getDepartments(array('activeonly' => true)) as $id => $name)
        $out[] = array('id' => (int) $id, 'name' => (string) $name);
    app_json(array('depts' => $out));
}

if ($route === 'act') {
    // one-off ticket actions: transfer, mark answered / unanswered, delete
    if ($_SERVER['REQUEST_METHOD'] !== 'POST')
        app_json(array('error' => 'method', 'message' => 'POST required'), 405);
    $in = app_body();
    $ticket = app_find_ticket(isset($in['id']) ? $in['id'] : 0);
    $role = $ticket->getRole($thisstaff);
    $action = isset($in['action']) ? $in['action'] : '';
    $denied = array('error' => 'perm', 'message' => __('Action denied. Contact admin for access'));
    $errors = array();

    if ($action === 'transfer') {
        if (!$role || !$role->hasPerm(Ticket::PERM_TRANSFER))
            app_json($denied, 403);
        $dept = Dept::lookup((int) (isset($in['deptId']) ? $in['deptId'] : 0));
        if (!$dept)
            app_json(array('error' => 'invalid', 'message' => __('Department selection required')), 422);
        $comments = trim((string) (isset($in['comments']) ? $in['comments'] : ''));
        $form = $ticket->getTransferForm(array(
            'dept' => array($dept->getId()),
            'refer' => !empty($in['refer']),
            'comments' => $comments === '' ? '' : '<p>' . nl2br(Format::htmlchars($comments)) . '</p>',
        ));
        if (!$form->isValid() || !$ticket->transfer($form, $errors))
            app_json(array('error' => 'invalid', 'message' => reset($errors) ?: __('Unable to transfer ticket')), 422);
    }
    elseif ($action === 'answered' || $action === 'unanswered') {
        if (!$role || !$role->hasPerm(Ticket::PERM_REPLY))
            app_json($denied, 403);
        if ($action === 'answered' ? !$ticket->markAnswered() : !$ticket->markUnAnswered())
            app_json(array('error' => 'invalid', 'message' => sprintf(__('Unable to mark ticket as %s'), $action)), 422);
    }
    elseif ($action === 'delete') {
        if (!$role || !$role->hasPerm(Ticket::PERM_DELETE))
            app_json($denied, 403);
        if (!$ticket->delete())
            app_json(array('error' => 'invalid', 'message' => __('Unable to delete the ticket')), 422);
        app_json(array('ok' => true, 'deleted' => true));
    }
    else
        app_json(array('error' => 'invalid', 'message' => 'Unknown action'), 400);

    $ticket = Ticket::lookup($ticket->getId());
    app_json(array('ok' => true, 'department' => $ticket->getDept() ? (string) $ticket->getDept()->getName() : null) + app_ticket_state($ticket));
}

if ($route === 'replyopts') {
    // what the reply box offers: canned responses, signatures, whether rich text is on
    $ticket = app_find_ticket(isset($_GET['id']) ? $_GET['id'] : 0);
    $dept = $ticket->getDept();
    $canned = array();
    if ($cfg->isCannedResponseEnabled())
        foreach (Canned::responsesByDeptId($ticket->getDeptId()) as $cid => $title)
            $canned[] = array('id' => (int) $cid, 'title' => (string) $title);
    $sig = function ($html) { return trim(strip_tags((string) $html)) === '' ? '' : (string) $html; };
    app_json(array(
        'richText' => (bool) $cfg->isRichTextEnabled(),
        'canned' => $canned,
        'signatures' => array(
            'mine' => $sig(Format::viewableImages($thisstaff->getSignature())),
            'dept' => $dept && $dept->isPublic() ? $sig(Format::viewableImages($dept->getSignature())) : '',
        ),
        'defaultSignature' => (string) $thisstaff->getDefaultSignatureType(),
    ));
}

if ($route === 'canned') {
    // one canned response with the ticket's variables filled in, as the classic reply box does
    $ticket = app_find_ticket(isset($_GET['id']) ? $_GET['id'] : 0);
    $cid = isset($_GET['cid']) ? (int) $_GET['cid'] : 0;
    $resp = $cid ? Canned::lookup($cid) : null;
    if (!$resp || !$resp->isEnabled() || !array_key_exists($resp->getId(), Canned::responsesByDeptId($ticket->getDeptId())))
        app_json(array('error' => 'canned', 'message' => __('No such premade reply')), 404);
    $html = $ticket->replaceVars($resp->getResponseWithImages(), array('recipient' => $ticket->getOwner()));
    app_json(array('html' => (string) $html, 'text' => (string) Format::html2text($html, 90)));
}

if ($route === 'post') {
    if ($_SERVER['REQUEST_METHOD'] !== 'POST')
        app_json(array('error' => 'method', 'message' => 'POST required'), 405);

    $in = app_body();
    $ticket = !empty($in['id']) ? Ticket::lookup((int) $in['id']) : null;
    if (!$ticket || !$ticket->checkStaffPerm($thisstaff))
        app_json(array('error' => 'ticket', 'message' => __('Access denied. Contact admin if you believe this is in error')), 404);

    $kind = isset($in['kind']) ? $in['kind'] : '';
    // The agent types plain text, so it is stored as a plain-text entry (format "text"): what is typed
    // is shown exactly as typed, and a "<b>" stays the characters < b >.
    $plain = trim((string) (isset($in['text']) ? $in['text'] : ''));
    $richHtml = isset($in['html']) ? trim((string) $in['html']) : '';
    if ($richHtml !== '' && $cfg->isRichTextEnabled()) {
        // rich text: osTicket's own sanitiser cleans it; "empty" is judged on the visible text
        $body = new HtmlThreadEntryBody($richHtml);
        $plain = trim(html_entity_decode(strip_tags($richHtml), ENT_QUOTES, 'UTF-8'));
        if ($plain === '' && stripos($richHtml, '<img') !== false)
            $plain = '[image]';
    }
    else
        $body = new TextThreadEntryBody($plain);
    $role = $ticket->getRole($thisstaff);
    $errors = array();
    $files = app_uploads($errors);
    if ($errors)
        app_json(array('error' => 'invalid', 'message' => reset($errors), 'errors' => $errors), 422);

    // ticket locks, as in the classic panel: only one agent writes at a time
    if ($cfg->isTicketLockEnabled()) {
        $lock = $ticket->acquireLock($thisstaff->getId());
        if (!$lock)
            app_json(array('error' => 'locked', 'message' => __('Action Denied. Ticket is locked by someone else!')), 409);
    }

    if ($kind === 'reply') {
        if (!$role || !$role->hasPerm(Ticket::PERM_REPLY))
            app_json(array('error' => 'perm', 'message' => __('Action denied. Contact admin for access')), 403);
        $min = $cfg->getMinStaffReplyChars();
        if ($plain === '')
            $errors['response'] = __('Response required');
        elseif ($min && mb_strlen($plain) < $min)
            $errors['response'] = sprintf(__('Response must be at least %d characters'), $min);
        if (!$errors && Banlist::isBanned($ticket->getEmail()))
            $errors['response'] = __('Email is in banlist. Must be removed to reply.');

        $replyTo = isset($in['replyTo']) && in_array($in['replyTo'], array('all', 'user', 'none')) ? $in['replyTo'] : 'all';
        $vars = array('response' => $body, 'reply-to' => $replyTo, 'files' => $files);
        $sigType = isset($in['signature']) ? $in['signature'] : 'none';
        $vars['signature'] = in_array($sigType, array('mine', 'dept'), true) ? $sigType : 'none';
        if (!empty($in['statusId']))
            $vars['reply_status_id'] = (int) $in['statusId'];

        $entry = $errors ? null : $ticket->postReply($vars, $errors, $replyTo !== 'none');
        if ($entry && !$errors) {
            $ticket->releaseLock($thisstaff->getId());
            Draft::deleteForNamespace('ticket.response.' . $ticket->getId(), $thisstaff->getId());
            app_json(array('ok' => true, 'entry' => app_entry($entry)));
        }
        app_json(array('error' => 'invalid', 'message' => reset($errors) ?: __('Unable to post the reply.'), 'errors' => $errors), 422);
    }

    if ($kind === 'note') {
        if ($plain === '')
            $errors['note'] = __('Note content is required');
        $title = isset($in['title']) ? trim((string) $in['title']) : '';
        $vars = array('note' => $body, 'title' => $title, 'files' => $files);
        $entry = $errors ? null : $ticket->postNote($vars, $errors, $thisstaff);
        if ($entry && !$errors) {
            $ticket->releaseLock($thisstaff->getId());
            Draft::deleteForNamespace('ticket.note.' . $ticket->getId(), $thisstaff->getId());
            app_json(array('ok' => true, 'entry' => app_entry($entry)));
        }
        app_json(array('error' => 'invalid', 'message' => reset($errors) ?: __('Unable to post internal note - missing or invalid data.'), 'errors' => $errors), 422);
    }

    app_json(array('error' => 'kind', 'message' => 'kind must be reply or note'), 400);
}

app_json(array('error' => 'route', 'message' => 'Unknown route'), 404);
