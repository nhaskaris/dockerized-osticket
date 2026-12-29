<?php
/*********************************************************************
    app-manage.php

    The Manage menu of the admin panel as JSON for the React screens.
    Included by app-api.php for the routes that start with "manage";
    only administrators get past the first line. One small description
    per kind of thing (help topics, SLA plans, API keys, pages ...):

        GET  r=managelist&res=sla[&p=&sort=&order=]   rows, columns, actions
        GET  r=manageitem&res=sla[&id=N]              form fields and values
        POST r=managesave&res=sla                     {id?, ...values}
        POST r=managemass&res=sla                     {action, ids[]}
**********************************************************************/
if (!defined('OSTSCPINC') || !isset($thisstaff))
    die('Access Denied');

if (!$thisstaff->isAdmin())
    app_json(array('error' => 'denied', 'message' => __('Access Denied')), 403);

require_once(INCLUDE_DIR.'class.sla.php');
require_once(INCLUDE_DIR.'class.email.php');
require_once(__DIR__.'/app-settings.php');
require_once(__DIR__.'/app-queue.php');
require_once(INCLUDE_DIR.'class.api.php');
require_once(INCLUDE_DIR.'class.page.php');
require_once(INCLUDE_DIR.'class.topic.php');
require_once(INCLUDE_DIR.'class.dept.php');
require_once(INCLUDE_DIR.'class.team.php');
require_once(INCLUDE_DIR.'class.dynamic_forms.php');
require_once(INCLUDE_DIR.'class.pagenate.php');
require_once(INCLUDE_DIR.'class.schedule.php');

function mg_fail($errors, $what, $verb) {
    $msg = isset($errors['err']) ? $errors['err'] : sprintf('%s %s',
        $verb == 'add' ? sprintf(__('Unable to add %s.'), $what) : sprintf(__('Unable to update %s.'), $what), __('Correct any errors below and try again.'));
    app_json(array('error' => 'invalid', 'message' => $msg, 'errors' => (object) $errors), 422);
}
function mg_opts($map, $keepKeys=false) {
    $o = array();
    foreach ((array) $map as $id => $name) $o[] = array('id' => $keepKeys ? (string) $id : (int) $id, 'name' => (string) $name);
    return $o;
}
function mg_s($in, $k) { return isset($in[$k]) && is_scalar($in[$k]) ? (string) $in[$k] : ''; }
function mg_b($in, $k) { return !empty($in[$k]) && $in[$k] !== 'false' && $in[$k] !== '0'; }
function mg_badge($on, $yes, $no) { return array('badge' => (bool) $on, 'label' => $on ? $yes : $no); }
function mg_ids($in) {
    $ids = array();
    foreach ((array) (isset($in['ids']) ? $in['ids'] : array()) as $i) if (is_numeric($i)) $ids[] = (int) $i;
    if (!$ids) app_json(array('error' => 'invalid', 'message' => sprintf(__('You must select at least %s.'), __('one item'))), 422);
    return $ids;
}
// the same wording as the classic pages
function mg_msg($count, $num, $one, $verb) {
    $done = array('enabled' => __('Successfully enabled %s'), 'disabled' => __('Successfully disabled %s'), 'archived' => __('Successfully archived %s'),
        'deleted' => __('Successfully deleted %s.'), 'activated' => __('Successfully activated %s'));
    $part = array('enabled' => __('%1$d of %2$d %3$s enabled'), 'disabled' => __('%1$d of %2$d %3$s disabled'), 'archived' => __('%1$d of %2$d %3$s archived'),
        'deleted' => __('%1$d of %2$d %3$s deleted'), 'activated' => __('%1$d of %2$d %3$s activated'));
    $fail = array('enabled' => __('Unable to enable %s'), 'disabled' => __('Unable to disable %s'), 'archived' => __('Unable to archive %s'),
        'deleted' => __('Unable to delete %s. They may be in use.'), 'activated' => __('Unable to activate %s'));
    if ($num && $num == $count) return array('ok' => true, 'message' => sprintf($done[$verb], $one));
    if ($num) return array('ok' => true, 'warn' => sprintf($part[$verb], $num, $count, $one));
    app_json(array('error' => 'invalid', 'message' => sprintf($fail[$verb], $one)), 422);
}

// the fields of a form with the same columns as the classic table; $disabled lists the ones switched off
function ad_form_fields($F, $disabled) {
    $out = array();
    foreach ($F->getDynamicFields() as $f) {
        $t = FormField::getFieldType($f->get('type'));
        $out[] = array('id' => (int) $f->get('id'), 'label' => (string) $f->get('label'), 'type' => (string) __($t[0]), 'visibility' => (string) $f->getVisibilityDescription(), 'name' => (string) $f->get('name'));
    }
    return $out;
}
// enable, disable or archive help topics, keeping the ticket filters that point at them in step
function mg_topic_flags($ids, $how) {
    global $cfg;
    $n = 0;
    $q = Topic::objects()->filter(array('topic_id__in' => $ids));
    if ($how != 'enable') $q->exclude(array('topic_id' => $cfg->getDefaultTopicId()));
    if ($how != 'enable') {
        $active = Topic::getHelpTopics(false, false);
        if (count(array_intersect($ids, array_keys($active))) == count($active) || count($ids) >= count(Topic::getAllHelpTopics()))
            app_json(array('error' => 'invalid', 'message' => __('At least one Topic must be Active')), 422);
    }
    foreach ($q as $t) {
        $t->setFlag(Topic::FLAG_ARCHIVED, $how == 'archive');
        $t->setFlag(Topic::FLAG_ACTIVE, $how == 'enable');
        $fa = FilterAction::objects()->filter(array('type' => 'topic', 'configuration' => '{"topic_id":' . $t->getId() . '}'));
        FilterAction::setFilterFlags($fa, 'Filter::FLAG_INACTIVE_HT', $how != 'enable');
        if ($t->save()) { $type = array('type' => 'edited', 'status' => $how == 'enable' ? 'Active' : ($how == 'archive' ? 'Archived' : 'Disabled')); Signal::send('object.edited', $t, $type); $n++; }
    }
    return $n;
}

/* ---- osTicket Form objects (plugin settings, schedule entries ...) <-> the generic field description ---- */
// the stable name of a field (the form name is a per-session hash)
function fb_key($f) { return $f->get('name') ?: $f->getFormName(); }
function fb_type($f) {
    if ($f instanceof BooleanField) return 'check';
    if ($f instanceof TextareaField) return 'textarea';
    if ($f instanceof ChoiceField) { $c = $f->getConfiguration(); return !empty($c['multiple']) ? 'multi' : 'select'; }
    if ($f instanceof DatetimeField) return 'date';
    if ($f instanceof TimeField) return 'time';
    if ($f instanceof SectionBreakField) return 'info';
    if ($f->get('widget') === 'PasswordWidget') return 'password';
    if ($f instanceof IntegerField) return 'number';
    return 'text';
}
function fb_fields($form, $tab = null) {
    $out = array();
    foreach ($form->getFields() as $f) {
        $t = fb_type($f);
        $c = $f->getConfiguration();
        $e = array('k' => fb_key($f), 'label' => (string) $f->getLocal('label'), 'type' => $t, 'required' => (bool) $f->get('required'), 'help' => (string) $f->getLocal('hint'));
        if ($tab) $e['tab'] = $tab;
        // shown only while another field has a given value
        if (($vc = $f->get('visibility')) instanceof VisibilityConstraint && !empty($vc->constraint->constraints)) {
            $when = array();
            foreach ($vc->constraint->constraints as $ck => $cv) {
                if (!is_string($ck) || !is_scalar($cv) || !preg_match('/^(.+)__(n?eq)$/', $ck, $m)) { $when = array(); break; }
                $when[] = array($m[1], is_string($cv) && strpos($cv, '|') !== false ? explode('|', $cv) : (is_bool($cv) ? $cv : (string) $cv), $m[2] === 'neq');
            }
            if ($when) $e['when'] = $when;
        }
        if ($t === 'select' || $t === 'multi') {
            $e['options'] = array();
            foreach ((array) $f->getChoices() as $k => $v) {
                if (is_array($v)) { foreach ($v as $k2 => $v2) $e['options'][] = array('id' => (string) $k2, 'name' => (string) $v2, 'group' => (string) $k); }
                else $e['options'][] = array('id' => (string) $k, 'name' => (string) $v);
            }
            if ($t === 'select' && !empty($c['prompt'])) $e['none'] = (string) $c['prompt'];
        }
        if ($t === 'check') $e['text'] = isset($c['desc']) ? (string) $c['desc'] : '';
        if ($t === 'info') $e['text'] = (string) $f->getLocal('hint');
        $out[] = $e;
    }
    return $out;
}
// what each field shows right now
function fb_values($form, $stored = array()) {
    $v = array();
    foreach ($form->getFields() as $f) {
        $t = fb_type($f);
        $w = $f->getWidget(); $w->parseValue(); $val = isset($w->value) ? $w->value : null;
        $k = fb_key($f);
        if ($t === 'check') $v[$k] = (bool) $val;
        elseif ($t === 'multi') $v[$k] = array_map('strval', array_keys((array) $val));
        elseif ($t === 'password') { $v[$k] = ''; if (!empty($stored[$k])) $v['_keep_' . $k] = true; }
        elseif ($t === 'select') { $v[$k] = is_array($val) ? (string) key($val) : (string) $val; }
        elseif ($t !== 'info') $v[$k] = is_scalar($val) ? (string) $val : '';
    }
    return $v;
}
// the request the classic page would have received
function fb_source($form, $in, $stored = array()) {
    $src = array();
    foreach ($form->getFields() as $f) {
        $k = fb_key($f); $sk = $f->getFormName();
        switch (fb_type($f)) {
        case 'check': if (!empty($in[$k]) && $in[$k] !== 'false') $src['_field-checkboxes'][] = $f->get('id'); break;
        case 'multi': $src[$sk] = $src[$k] = array_map('strval', (array) (isset($in[$k]) ? $in[$k] : array())); break;
        case 'info': break;
        case 'password':
            // left empty = keep what is stored
            $val = isset($in[$k]) && is_scalar($in[$k]) ? (string) $in[$k] : '';
            if ($val === '' && isset($stored[$k]) && is_scalar($stored[$k])) $val = (string) $stored[$k];
            $src[$sk] = $src[$k] = $val; break;
        default: $src[$sk] = $src[$k] = isset($in[$k]) && is_scalar($in[$k]) ? (string) $in[$k] : '';
        }
    }
    return $src;
}
function fb_errors($form) {
    $e = array();
    foreach ($form->getFields() as $f) if (($m = $f->errors())) $e[fb_key($f)] = is_array($m) ? implode(' ', $m) : (string) $m;
    return $e;
}

/* ---- schedules: plain values for the entry form (the classic one went through date widgets) ---- */
function sc_clean_time($v) { $t = DateTime::createFromFormat('!H:i', trim((string) $v)); return $t ? $t : null; }
// the entry as the form shows it
function sc_entry_values($e) {
    $i = $e->getInfo();
    $starts = $e->getStartsDatetime(); $ends = $e->getEndsDatetime();
    $v = array('name' => (string) $e->getName(), 'repeats' => (string) $i['repeats'], 'starts_on' => $starts->format('Y-m-d'), 'starts_at' => $starts->format('H:i'), 'ends_at' => $ends->format('H:i'),
        'allday' => (bool) $e->isFullDay(), 'stops_on' => $i['stops_on'] ? $e->getStopsDatetime()->format('Y-m-d') : '',
        'weekly_day' => '', 'monthly' => 'day', 'monthly_day' => '', 'yearly' => 'date', 'yearly_month' => '', 'yearly_day' => '');
    switch ($i['repeats']) {
    case 'weekly': $v['weekly_day'] = (string) $i['day']; break;
    case 'weekdays': case 'weekends': $v['weekly_day'] = $i['repeats']; $v['repeats'] = 'weekly'; break;
    case 'monthly': $v['monthly'] = $i['week'] ? (string) $i['week'] : 'day'; $v['monthly_day'] = (string) $i['day']; break;
    case 'yearly': $v['yearly'] = $i['week'] ? (string) $i['week'] : 'date'; $v['yearly_month'] = (string) $i['month']; $v['yearly_day'] = (string) $i['day']; break;
    }
    return $v;
}
function sc_entry_fields($tz, $holidays) {
    $req = __('Selection required');
    $weeks = array('1' => __('First'), '2' => __('Second'), '3' => __('Third'), '4' => __('Fourth'), '5' => __('Fifth'), '-1' => __('Last'));
    $days = mg_opts(ScheduleEntry::getTranslatedDays(), true);
    $rep = array('repeats', 'weekly'); 
    return array(
        array('k' => 'name', 'label' => __('Name'), 'type' => 'text'),
        array('k' => 'starts_on', 'label' => __('Starts on'), 'type' => 'date'),
        array('k' => 'allday', 'label' => __('All Day'), 'type' => 'check', 'text' => __('Full 24-hour day')),
        array('k' => 'starts_at', 'label' => __('Starts at'), 'type' => 'time', 'when' => array('allday', false)),
        array('k' => 'ends_at', 'label' => __('Ends at'), 'type' => 'time', 'when' => array('allday', false)),
        array('k' => 'repeats', 'label' => __('Repeats'), 'type' => 'select', 'options' => mg_opts(ScheduleEntry::getFrequencies(), true)),
        array('k' => 'stops_on', 'label' => __('Until'), 'type' => 'date', 'help' => __('Forever'), 'when' => array('repeats', array('daily', 'weekly', 'monthly', 'yearly'))),
        array('k' => 'weekly_day', 'label' => __('Day of the Week'), 'type' => 'select', 'options' => array_merge($days, array(array('id' => 'weekdays', 'name' => sprintf('%s (%s)', __('Weekdays'), __('Mon-Fri'))), array('id' => 'weekends', 'name' => sprintf('%s (%s)', __('Weekends'), __('Sat-Sun'))))), 'none' => __('Select Day of the Week'), 'when' => array('repeats', 'weekly')),
        array('k' => 'monthly', 'label' => __('On the'), 'type' => 'select', 'options' => mg_opts(array('day' => __('Day of the Month Entered')) + $weeks, true), 'when' => array('repeats', 'monthly')),
        array('k' => 'monthly_day', 'label' => __('Day'), 'type' => 'select', 'options' => $days, 'none' => __('Day'), 'when' => array(array('repeats', 'monthly'), array('monthly', 'day', true))),
        array('k' => 'yearly', 'label' => __('On the'), 'type' => 'select', 'options' => mg_opts(array('date' => __('Date Entered')) + $weeks, true), 'when' => array('repeats', 'yearly')),
        array('k' => 'yearly_day', 'label' => __('Day'), 'type' => 'select', 'options' => $days, 'none' => __('Day'), 'when' => array(array('repeats', 'yearly'), array('yearly', 'date', true))),
        array('k' => 'yearly_month', 'label' => __('In'), 'type' => 'select', 'options' => mg_opts(ScheduleEntry::getMonths(), true), 'none' => __('Month'), 'when' => array(array('repeats', 'yearly'), array('yearly', 'date', true))));
}
// the same checks and the same columns as ScheduleEntryForm::process()
function sc_entry_process($sch, $in, $eid, &$errors) {
    $req = __('Selection required'); $need = __('This is a required field');
    $name = trim(mg_s($in, 'name')); $rep = mg_s($in, 'repeats'); $all = mg_b($in, 'allday');
    if ($name === '') $errors['name'] = $need;
    if (!isset(ScheduleEntry::getFrequencies()[$rep])) $errors['repeats'] = $req;
    $startsOn = DateTime::createFromFormat('!Y-m-d', mg_s($in, 'starts_on'));
    if (!$startsOn) $errors['starts_on'] = __('Valid Start Date required');
    $stopsOn = null;
    if ($rep !== 'never' && mg_s($in, 'stops_on') !== '') {
        $stopsOn = DateTime::createFromFormat('!Y-m-d', mg_s($in, 'stops_on'));
        if (!$stopsOn) $errors['stops_on'] = __('Valid Start Date required');
        elseif ($startsOn && $stopsOn->getTimestamp() <= $startsOn->getTimestamp()) $errors['stops_on'] = __('Must be in the future');
    }
    $sa = '00:00'; $ea = '23:59';
    if (!$all) {
        $a = sc_clean_time(mg_s($in, 'starts_at')); $b = sc_clean_time(mg_s($in, 'ends_at'));
        if (!$a) $errors['starts_at'] = $need;
        if (!$b) $errors['ends_at'] = $need;
        if ($a && $b) { if ($a->getTimestamp() >= $b->getTimestamp() + 59) $errors['ends_at'] = __('Invalid time span'); $sa = $a->format('H:i'); $ea = $b->format('H:i'); }
    }
    $wd = mg_s($in, 'weekly_day'); $mo = mg_s($in, 'monthly'); $yr = mg_s($in, 'yearly');
    if ($rep === 'weekly' && !in_array($wd, array('1', '2', '3', '4', '5', '6', '7', 'weekdays', 'weekends'), true)) $errors['weekly_day'] = $req;
    if ($rep === 'monthly') { if ($mo === '') $errors['monthly'] = $req; elseif ($mo !== 'day' && !isset(ScheduleEntry::getTranslatedDays()[(int) mg_s($in, 'monthly_day')])) $errors['monthly_day'] = $req; }
    if ($rep === 'yearly') {
        if ($yr === '') $errors['yearly'] = $req;
        elseif ($yr !== 'date') {
            if (!isset(ScheduleEntry::getTranslatedDays()[(int) mg_s($in, 'yearly_day')])) $errors['yearly_day'] = $req;
            if (!isset(ScheduleEntry::getMonths()[(int) mg_s($in, 'yearly_month')])) $errors['yearly_month'] = $req;
        }
    }
    if ($errors) return false;
    $vars = array('name' => $name, 'repeats' => $rep);
    $dt = DateTimeImmutable::createFromMutable($startsOn);
    list($h, $m) = explode(':', $sa); $starts = $dt->setTime($h, $m, 0);
    list($h, $m) = explode(':', $ea); $ends = $dt->setTime($h, $m, $m == '00' ? 0 : 59);
    $vars['starts_on'] = $starts->format('Y-m-d'); $vars['starts_at'] = $starts->format('H:i:s');
    $vars['ends_on'] = $ends->format('Y-m-d'); $vars['ends_at'] = $ends->format('H:i:s');
    if ($stopsOn) $vars['stops_on'] = $stopsOn->format('Y-m-d H:i:s');
    switch ($rep) {
    case 'weekly':
        if ($wd === 'weekdays' || $wd === 'weekends') $vars['repeats'] = $wd; else $vars['day'] = (int) $wd;
        break;
    case 'monthly':
        if ($mo === 'day') $vars['day'] = (int) $startsOn->format('d'); else { $vars['week'] = (int) $mo; $vars['day'] = (int) mg_s($in, 'monthly_day'); }
        break;
    case 'yearly':
        if ($yr === 'date') { $vars['day'] = (int) $startsOn->format('d'); $vars['month'] = (int) $startsOn->format('m'); }
        else { $vars['week'] = (int) $yr; $vars['day'] = (int) mg_s($in, 'yearly_day'); $vars['month'] = (int) mg_s($in, 'yearly_month'); }
        break;
    }
    $chk = $vars; if ($eid) $chk['id'] = $eid;
    if (!$sch->isEntryUnique($chk, $errors)) return false;
    // columns this kind of entry does not use are cleared
    return $vars + array('stops_on' => null, 'day' => null, 'week' => null, 'month' => null);
}

/* ---- the field editor shared by custom forms and the properties of custom lists ---- */
function fe_types() {
    $out = array();
    foreach (FormField::allTypes() as $group => $types)
        foreach ($types as $type => $nfo)
            $out[] = array('id' => (string) $type, 'name' => (string) __($nfo[0]), 'group' => (string) __($group), 'add' => !(isset($nfo[2]) && !$nfo[2]));
    return $out;
}
function fe_modes() {
    $out = array();
    foreach (DynamicFormField::allRequirementModes() as $m => $I) $out[] = array('id' => (string) $m, 'name' => (string) $I['desc']);
    return $out;
}
function fe_rows($fields) {
    $rows = array();
    foreach ($fields as $f) {
        $rows[] = array('id' => (int) $f->get('id'), 'label' => (string) $f->get('label'), 'type' => (string) $f->get('type'), 'name' => (string) $f->get('name'), 'sort' => (int) $f->get('sort'),
            'vis' => (string) $f->getVisibilityDescription(), 'can' => (bool) $f->isDeletable(), 'typeLocked' => !$f->getImpl()->isChangeable() || !$f->isChangeable(), 'nameLocked' => (bool) $f->isNameForced(), 'config' => (bool) $f->isConfigurable());
    }
    return $rows;
}
function fe_msgs($f) {
    return implode(' ', array_map(function ($m) { return is_array($m) ? implode(' ', $m) : (string) $m; }, $f->errors())) ?: __('Field has validation errors');
}
// reads the rows the page sent and changes the fields in memory; nothing is stored until fe_commit
function fe_apply($form, $in, $isList, &$errors, &$ops) {
    $rows = array();
    foreach ((array) (isset($in['fields']) ? $in['fields'] : array()) as $r) if (is_array($r) && isset($r['id'])) $rows[(int) $r['id']] = $r;
    $ops = array('delete' => array(), 'save' => array(), 'new' => array());
    $names = array(); $max = 0;
    $bad = function ($name) { return preg_match('/[.{}\'"`; ]/u', $name); };
    foreach ($form->getDynamicFields() as $field) {
        $id = (int) $field->get('id');
        $max = max($max, (int) $field->get('sort'));
        if (!isset($rows[$id])) { if ($field->get('name')) $names[] = strtolower($field->get('name')); continue; }
        $r = $rows[$id];
        if (!empty($r['del']) && $field->isDeletable()) { $ops['delete'][] = array($field, !$isList && !empty($r['deldata'])); continue; }
        if (isset($r['type']) && $field->isChangeable() && $field->getImpl()->isChangeable()) $field->set('type', mg_s($r, 'type'));
        if (isset($r['name']) && !$field->isNameForced()) $field->set('name', trim(mg_s($r, 'name')));
        foreach (array('sort', 'label') as $k) if (isset($r[$k])) $field->set($k, mg_s($r, $k));
        if (in_array(strtolower($field->get('name')), $names)) $field->addError(__('Field variable name is not unique'), 'name');
        if ($isList && $bad($field->get('name'))) $field->addError(__('Invalid character in variable name. Please use letters and numbers only.'), 'name');
        if (!$isList && $form->get('type') == 'T' && $field->get('name') == 'subject' && ($impl = $field->getField(false)->getImpl()) && !$impl->hasData())
            $field->addError(__('The issue summary must be a field that supports user input, such as short answer'), 'type');
        if ($field->get('name')) $names[] = strtolower($field->get('name'));
        if ($field->isValid()) $ops['save'][] = $field;
        else $errors['f' . $id] = fe_msgs($field);
        $max = max($max, (int) $field->get('sort'));
    }
    foreach ((array) (isset($in['newfields']) ? $in['newfields'] : array()) as $i => $r) {
        if (!is_array($r) || trim(mg_s($r, 'label')) === '') continue;
        $field = DynamicFormField::create(array('sort' => (int) mg_s($r, 'sort') ?: ++$max, 'label' => mg_s($r, 'label'), 'type' => mg_s($r, 'type'), 'name' => trim(mg_s($r, 'name')),
            'flags' => $isList ? DynamicFormField::FLAG_ENABLED | DynamicFormField::FLAG_AGENT_VIEW | DynamicFormField::FLAG_AGENT_EDIT : 0));
        if (!$isList) $field->setRequirementMode(mg_s($r, 'vis') ?: 'a');
        if (in_array(strtolower($field->get('name')), $names)) $field->addError(__('Field variable name is not unique'), 'name');
        if ($isList && $bad($field->get('name'))) $field->addError(__('Invalid character in variable name. Please use letters and numbers only.'), 'name');
        if ($field->isValid()) { $ops['new'][] = $field; if ($field->get('name')) $names[] = strtolower($field->get('name')); }
        else $errors['n' . $i] = fe_msgs($field);
    }
}
function fe_commit($form, $ops) {
    foreach ($ops['delete'] as $d) {
        if ($d[1]) DynamicFormEntryAnswer::objects()->filter(array('field_id' => $d[0]->get('id')))->delete();
        $d[0]->delete();
    }
    foreach ($ops['save'] as $f) $f->save();
    foreach ($ops['new'] as $f) { $f->form = $form; $f->save(); }
}
// property fields get a prefix so they can not clash with the item's own fields
function fb_prefix($rows, $p) { foreach ($rows as &$r) $r['k'] = $p . $r['k']; return $rows; }
function fb_unprefix($in, $p) { $o = array(); foreach ($in as $k => $v) if (strpos($k, $p) === 0) $o[substr($k, strlen($p))] = $v; return $o; }

$mg_status = array(array('id' => 1, 'name' => __('Active')), array('id' => 0, 'name' => __('Disabled')));

/* One description per resource.
   cols:   [key, label, sort-key?]            row(o): values by column key (+ id, locked?)
   rows(): the objects for one page           count(): how many in all
   fields: [k, label, type, ...]              values(o): current values
   save(in, errors, o): the saved object or false; delete(o): true/false */
function mg_res($name) {
    global $cfg, $mg_status;
    switch ($name) {
    case 'sla':
        $sorts = array('name' => 'name', 'status' => 'flags', 'period' => 'grace_period', 'created' => 'created', 'updated' => 'updated');
        return array('title' => __('Service Level Agreements'), 'add' => __('Add New SLA Plan'), 'one' => 'selected SLA plan', 'many' => 'selected SLA plans', 'what' => __('this SLA plan'), 'sorts' => $sorts, 'defsort' => 'name',
            'cols' => array(array('name', __('Name'), 'name'), array('status', __('Status'), 'status'), array('period', __('Grace Period (hrs)'), 'period'), array('created', __('Date Added'), 'created'), array('updated', __('Last Updated'), 'updated')),
            'query' => function () { return SLA::objects(); },
            'row' => function ($o) use ($cfg) {
                return array('id' => (int) $o->getId(), 'locked' => false, 'name' => $o->getName() . ($o->getId() == $cfg->getDefaultSLAId() ? ' (' . __('Default') . ')' : ''),
                    'status' => mg_badge($o->isActive(), __('Active'), __('Disabled')), 'period' => (string) $o->getGracePeriod(), 'created' => (string) Format::date($o->getCreateDate()), 'updated' => (string) Format::datetime($o->getUpdateDate()));
            },
            'acts' => array(array('enable', __('Enable')), array('disable', __('Disable'), true), array('delete', __('Delete'), true, '1')),
            'fields' => function ($o) use ($mg_status) {
                $sch = array(); if (($ss = BusinessHoursSchedule::getSchedules())) foreach ($ss as $s) $sch[] = array('id' => (int) $s->getId(), 'name' => (string) $s->getName());
                return array(
                    array('k' => 'name', 'label' => __('Name'), 'type' => 'text'),
                    array('k' => 'isactive', 'label' => __('Status'), 'type' => 'select', 'options' => $mg_status, 'num' => true),
                    array('k' => 'grace_period', 'label' => __('Grace Period (hrs)'), 'type' => 'number', 'help' => __('Length of time in hours before a ticket becomes overdue.')),
                    array('k' => 'schedule_id', 'label' => __('Schedule'), 'type' => 'select', 'options' => $sch, 'none' => __('24/7'), 'num' => true),
                    array('k' => 'transient', 'label' => __('Transient'), 'type' => 'check', 'help' => __('SLA can be overridden on ticket transfer or help topic change')),
                    array('k' => 'disable_overdue_alerts', 'label' => __('Ticket Overdue Alerts'), 'type' => 'check', 'text' => __('<strong>Disable</strong> overdue alerts notices')),
                    array('k' => 'notes', 'label' => __('Internal Notes'), 'type' => 'textarea'));
            },
            'values' => function ($o) {
                if (!$o) return array('name' => '', 'isactive' => 1, 'grace_period' => '', 'schedule_id' => 0, 'transient' => false, 'disable_overdue_alerts' => false, 'notes' => '');
                $i = $o->getInfo();
                return array('name' => (string) $o->getName(), 'isactive' => $o->isActive() ? 1 : 0, 'grace_period' => (string) $o->getGracePeriod(), 'schedule_id' => (int) $o->schedule_id, 'transient' => (bool) $i['transient'], 'disable_overdue_alerts' => (bool) $i['disable_overdue_alerts'], 'notes' => (string) $o->notes);
            },
            'save' => function ($in, &$errors, $o) {
                $new = !$o; $o = $o ?: SLA::create();
                $v = array('id' => $new ? '' : $o->getId(), 'name' => mg_s($in, 'name'), 'isactive' => (int) mg_s($in, 'isactive'), 'grace_period' => mg_s($in, 'grace_period'), 'schedule_id' => (int) mg_s($in, 'schedule_id'), 'notes' => mg_s($in, 'notes'));
                if (mg_b($in, 'transient')) $v['transient'] = 1;
                if (mg_b($in, 'disable_overdue_alerts')) $v['disable_overdue_alerts'] = 1;
                if ($new) $v['enable_priority_escalation'] = 0;
                else { $i = $o->getInfo(); $v['enable_priority_escalation'] = $i['enable_priority_escalation']; }
                if (!$o->update($v, $errors)) return false;
                return $o;
            },
            'delete' => function ($o) use ($cfg) { return $o->getId() != $cfg->getDefaultSLAId() && $o->delete(); },
            'lookup' => function ($id) { return SLA::lookup($id); },
            'enable' => function ($ids) { return SLA::objects()->filter(array('id__in' => $ids))->update(array('flags' => SqlExpression::bitor(new SqlField('flags'), SLA::FLAG_ACTIVE))); },
            'disable' => function ($ids) { return SLA::objects()->filter(array('id__in' => $ids))->update(array('flags' => SqlExpression::bitand(new SqlField('flags'), ~SLA::FLAG_ACTIVE))); },
        );

    case 'apikey':
        API::ensureSchema();
        $sorts = array('key' => 'key_prefix', 'status' => 'isactive', 'ip' => 'ipaddr', 'date' => 'created', 'created' => 'created', 'updated' => 'updated', 'used' => 'last_used', 'expires' => 'expires');
        return array('title' => __('API Keys'), 'add' => __('Add New API Key'), 'one' => 'selected API key', 'many' => 'selected API keys', 'what' => __('this API key'), 'sorts' => $sorts, 'defsort' => 'key', 'sql' => array('table' => API_KEY_TABLE, 'cols' => 'id,key_prefix,ipaddr,isactive,created,updated,last_used,expires'),
            'cols' => array(array('key', __('API Key'), 'key'), array('ip', __('IP Address'), 'ip'), array('status', __('Status'), 'status'), array('used', __('Last used'), 'used'), array('expires', __('Expires'), 'expires'), array('created', __('Date Added'), 'date')),
            'row' => function ($o) {
                $expired = $o['expires'] && strtotime($o['expires']) < time();
                return array('id' => (int) $o['id'], 'locked' => false, 'key' => (string) $o['key_prefix'] . '…', 'ip' => (string) $o['ipaddr'],
                    'status' => $expired ? mg_badge(0, '', __('Expired')) : mg_badge($o['isactive'], __('Active'), __('Disabled')),
                    'used' => $o['last_used'] ? (string) Format::datetime($o['last_used']) : __('Never'),
                    'expires' => $o['expires'] ? (string) Format::date($o['expires']) : '—',
                    'created' => (string) Format::date($o['created']));
            },
            'acts' => array(array('enable', __('Enable')), array('disable', __('Disable'), true), array('delete', __('Delete'), true, '1')),
            'fields' => function ($o) use ($mg_status) {
                $f = array();
                if ($o) $f[] = array('k' => 'apikey', 'label' => __('API Key'), 'type' => 'readonly', 'group' => __('Key'), 'wide' => true, 'help' => __('Only the start of the key is kept; the full key was shown once when it was made'));
                $f[] = array('k' => 'ipaddr', 'label' => __('IP Address'), 'type' => 'text', 'group' => __('Key'), 'readonly' => (bool) $o, 'help' => $o ? '' : __('The address the requests come from; 0.0.0.0 allows any address'));
                $f[] = array('k' => 'isactive', 'label' => __('Status'), 'type' => 'select', 'group' => __('Key'), 'options' => $mg_status, 'num' => true);
                if ($o) $f[] = array('k' => 'usage', 'label' => __('Use'), 'type' => 'readonly', 'group' => __('Key'), 'wide' => true);
                $f[] = array('k' => 'can_create_tickets', 'label' => '', 'group' => __('Permissions'), 'type' => 'check', 'text' => __('Can Create Tickets <em>(XML/JSON/EMAIL)</em>'));
                $f[] = array('k' => 'can_reply_tickets', 'label' => '', 'group' => __('Permissions'), 'type' => 'check', 'text' => __('Can Reply to Tickets <em>(JSON)</em>'));
                $f[] = array('k' => 'scope_read', 'label' => '', 'group' => __('Permissions'), 'type' => 'check', 'text' => __('Can read tickets and their attachments'));
                $f[] = array('k' => 'scope_assign', 'label' => '', 'group' => __('Permissions'), 'type' => 'check', 'text' => __('Can assign tickets to agents'));
                $f[] = array('k' => 'scope_meta', 'label' => '', 'group' => __('Permissions'), 'type' => 'check', 'text' => __('Can read help topics, departments, teams and lists'));
                $f[] = array('k' => 'scope_manage', 'label' => '', 'group' => __('Permissions'), 'type' => 'check', 'text' => __('Can manage filters and list items'));
                $f[] = array('k' => 'can_exec_cron', 'label' => '', 'group' => __('Permissions'), 'type' => 'check', 'text' => __('Can Execute Cron'));
                $f[] = array('k' => 'extra_ips', 'label' => __('More addresses'), 'group' => __('Limits'), 'type' => 'textarea', 'help' => __('One address or range (such as 10.0.0.0/24) per line; the key also works from these'));
                $f[] = array('k' => 'expires', 'label' => __('Expires'), 'group' => __('Limits'), 'type' => 'date', 'help' => __('Works until the end of this day; leave empty for no end'));
                $topics = array();
                foreach (Topic::getHelpTopics(false, Topic::DISPLAY_DISABLED) as $tid => $tname) $topics[] = array('id' => (string) $tid, 'name' => (string) $tname);
                $depts = array();
                foreach (Dept::getDepartments() as $did => $dname) $depts[] = array('id' => (string) $did, 'name' => (string) $dname);
                $f[] = array('k' => 'topic_ids', 'label' => __('Only these help topics'), 'group' => __('Limits'), 'type' => 'multi', 'options' => $topics, 'help' => __('Tickets from this key may only use the ticked topics; tick none for any'));
                $f[] = array('k' => 'dept_ids', 'label' => __('Only these departments'), 'group' => __('Limits'), 'type' => 'multi', 'options' => $depts, 'help' => __('Tickets from this key may only go to the ticked departments; tick none for any'));
                $f[] = array('k' => 'rate_limit', 'label' => __('Requests per minute'), 'group' => __('Limits'), 'type' => 'number', 'help' => __('Over this many requests in a minute the key gets "too many requests" until the next minute; leave empty for no limit'));
                $f[] = array('k' => 'notes', 'label' => __('Internal Notes'), 'type' => 'textarea', 'group' => __('Notes'));
                return $f;
            },
            'values' => function ($o) {
                if (!$o) return array('ipaddr' => '', 'isactive' => 1, 'can_create_tickets' => true, 'can_reply_tickets' => false, 'can_exec_cron' => false, 'scope_read' => true, 'scope_assign' => false, 'scope_meta' => false, 'scope_manage' => false, 'notes' => '', 'extra_ips' => '', 'expires' => '', 'rate_limit' => '', 'topic_ids' => array(), 'dept_ids' => array());
                $h = $o->getHashtable();
                $old = $o->getOldKeyUntil();
                $usage = ($old ? sprintf(__('The previous key still works until %s'), Format::datetime($old)) . '. ' : '') . ($h['last_used'] ? sprintf(__('%1$s from %2$s, %3$d requests in all'), Format::datetime($h['last_used']), $h['last_ip'], (int) $h['uses']) : __('Never used'));
                return array('apikey' => $o->getKeyPrefix() . '…', 'ipaddr' => (string) $h['ipaddr'], 'isactive' => (int) (bool) $h['isactive'], 'can_create_tickets' => (bool) $h['can_create_tickets'], 'can_reply_tickets' => (bool) $h['can_reply_tickets'], 'can_exec_cron' => (bool) $h['can_exec_cron'], 'notes' => (string) $h['notes'],
                    'scope_read' => $o->hasScope('read'), 'scope_assign' => $o->hasScope('assign'), 'scope_meta' => $o->hasScope('meta'), 'scope_manage' => $o->hasScope('manage'),
                    'rate_limit' => $o->getRateLimit() ?: '',
                    'extra_ips' => implode("\n", $o->getExtraIPs()), 'expires' => $h['expires'] ? substr($h['expires'], 0, 10) : '', 'topic_ids' => array_map('strval', $o->getTopicIds()), 'dept_ids' => array_map('strval', $o->getDeptIds()), 'usage' => $usage);
            },
            'save' => function ($in, &$errors, $o) {
                $v = array('ipaddr' => mg_s($in, 'ipaddr'), 'isactive' => (int) mg_s($in, 'isactive'), 'notes' => mg_s($in, 'notes'),
                    'extra_ips' => mg_s($in, 'extra_ips'), 'expires' => mg_s($in, 'expires'), 'rate_limit' => mg_s($in, 'rate_limit'),
                    'topic_ids' => isset($in['topic_ids']) && is_array($in['topic_ids']) ? $in['topic_ids'] : array(),
                    'dept_ids' => isset($in['dept_ids']) && is_array($in['dept_ids']) ? $in['dept_ids'] : array());
                foreach (array('can_create_tickets', 'can_reply_tickets', 'can_exec_cron') as $k) if (mg_b($in, $k)) $v[$k] = 1;
                $v['scopes'] = array();
                foreach (array_keys(API::$extraScopes) as $k) if (mg_b($in, 'scope_' . $k)) $v['scopes'][] = $k;
                if ($o) { return $o->update($v, $errors) ? $o : false; }
                $id = API::add($v, $errors);
                return $id ? API::lookup($id) : false;
            },
            'delete' => function ($o) { return $o->delete(); },
            'lookup' => function ($id) { return API::lookup($id); },
            'enable' => function ($ids) { db_query('UPDATE ' . API_KEY_TABLE . ' SET isactive=1 WHERE id IN (' . implode(',', array_map('intval', $ids)) . ')'); return db_affected_rows(); },
            'disable' => function ($ids) { db_query('UPDATE ' . API_KEY_TABLE . ' SET isactive=0 WHERE id IN (' . implode(',', array_map('intval', $ids)) . ')'); return db_affected_rows(); },
        );

    case 'page':
        $sorts = array('name' => 'name', 'status' => 'isactive', 'created' => 'created', 'updated' => 'updated', 'type' => 'type');
        $types = array('landing' => __('Landing Page'), 'offline' => __('Offline Page'), 'thank-you' => __('Thank-You Page'), 'other' => __('Other'));
        return array('title' => __('Site Pages'), 'add' => __('Add New Page'), 'one' => 'selected site page', 'many' => 'selected site pages', 'what' => __('this site page'), 'sorts' => $sorts, 'defsort' => 'name',
            'cols' => array(array('name', __('Name'), 'name'), array('type', __('Type'), 'type'), array('status', __('Status'), 'status'), array('created', __('Date Added'), 'created'), array('updated', __('Last Updated'), 'updated')),
            'query' => function () { return Page::objects()->filter(array('type__in' => array('other', 'landing', 'thank-you', 'offline'))); },
            'row' => function ($o) use ($types, $cfg) {
                $inuse = $o->isInUse();
                return array('id' => (int) $o->getId(), 'locked' => false, 'name' => $o->getName() . ($inuse ? ' (' . __('in-use') . ')' : ''), 'type' => isset($types[$o->getType()]) ? $types[$o->getType()] : $o->getType(),
                    'status' => mg_badge($o->isActive(), __('Active'), __('Disabled')), 'created' => (string) Format::date($o->getCreateDate()), 'updated' => (string) Format::datetime($o->getUpdateDate()));
            },
            'acts' => array(array('enable', __('Enable')), array('disable', __('Disable'), true), array('delete', __('Delete'), true, '1')),
            'fields' => function ($o) use ($mg_status, $types) {
                return array(
                    array('k' => 'name', 'label' => __('Name'), 'type' => 'text'),
                    array('k' => 'type', 'label' => __('Type'), 'type' => 'select', 'options' => mg_opts($types, true)),
                    array('k' => 'isactive', 'label' => __('Status'), 'type' => 'select', 'options' => $mg_status, 'num' => true),
                    array('k' => 'body', 'label' => __('Page Body'), 'type' => 'rich'),
                    array('k' => 'notes', 'label' => __('Internal Notes'), 'type' => 'textarea'));
            },
            'values' => function ($o) {
                if (!$o) return array('name' => '', 'type' => 'other', 'isactive' => 1, 'body' => '', 'notes' => '');
                return array('name' => (string) $o->getName(), 'type' => (string) $o->getType(), 'isactive' => $o->isActive() ? 1 : 0, 'body' => (string) $o->getBody(), 'notes' => (string) $o->notes);
            },
            'save' => function ($in, &$errors, $o) {
                $new = !$o; $o = $o ?: Page::create();
                $v = array('id' => $new ? '' : $o->getId(), 'name' => mg_s($in, 'name'), 'type' => mg_s($in, 'type'), 'isactive' => (int) mg_s($in, 'isactive'), 'body' => mg_s($in, 'body'), 'notes' => mg_s($in, 'notes'));
                if (!$o->update($v, $errors)) return false;
                return $o;
            },
            'delete' => function ($o) use ($cfg) { return !in_array($o->getId(), $cfg->getDefaultPages()) && $o->delete(); },
            'lookup' => function ($id) { return Page::lookup($id); },
            'enable' => function ($ids) { return Page::objects()->filter(array('id__in' => $ids))->update(array('isactive' => 1)); },
            'disable' => function ($ids) { global $cfg; $n = 0; foreach (Page::objects()->filter(array('id__in' => $ids)) as $p) if (!in_array($p->getId(), $cfg->getDefaultPages()) && $p->disable()) $n++; return $n; },
        );

    case 'schedule':
        $sorts = array('name' => 'name', 'type' => 'flags', 'created' => 'created', 'updated' => 'updated');
        return array('title' => __('Schedules'), 'add' => __('Add New Schedule'), 'one' => 'selected schedule', 'many' => 'selected schedules', 'what' => __('this schedule'), 'sorts' => $sorts, 'defsort' => 'name',
            'cols' => array(array('name', __('Name'), 'name'), array('type', __('Type'), 'type'), array('created', __('Created'), 'created'), array('updated', __('Last Updated'), 'updated')),
            'query' => function () { return Schedule::objects(); },
            'row' => function ($o) {
                return array('id' => (int) $o->getId(), 'locked' => false, 'name' => $o->getName() . ' (' . $o->getNumEntries() . ')', 'type' => (string) $o->getTypeDesc(), 'created' => (string) Format::date($o->getCreated()), 'updated' => (string) Format::datetime($o->getUpdated()));
            },
            'acts' => array(array('delete', __('Delete'), true, '1')),
            'fields' => function ($o) {
                $tz = array(); foreach (DateTimeZone::listIdentifiers() as $z) $tz[] = array('id' => $z, 'name' => str_replace('/', ' / ', $z));
                return array(
                    array('k' => 'name', 'label' => __('Name'), 'type' => 'text'),
                    $o ? array('k' => 'type', 'label' => __('Type'), 'type' => 'readonly') : array('k' => 'type', 'label' => __('Type'), 'type' => 'select', 'options' => mg_opts(Schedule::getTypes(), true)),
                    array('k' => 'timezone', 'label' => __('Timezone'), 'type' => 'select', 'options' => $tz, 'none' => __("Schedule's timezone"), 'zero' => '', 'help' => __('Leave selection empty for Floating Timezone')),
                    array('k' => 'description', 'label' => __('Description'), 'type' => 'textarea'));
            },
            'values' => function ($o) {
                if (!$o) return array('name' => '', 'type' => 'bizhrs', 'timezone' => '', 'description' => '', 'holidays' => array());
                return array('name' => (string) $o->getName(), 'type' => (string) $o->getTypeDesc(), 'timezone' => (string) $o->timezone, 'description' => (string) $o->description, 'holidays' => array_map('intval', $o->getHolidays() ?: array()));
            },
            'clone' => function ($src, $v) { $v['type'] = $src->isBusinessHours() ? 'bizhrs' : 'hdays'; $v['timezone'] = (string) $src->timezone; $v['description'] = 'Copy of ' . $src->getName(); $v['clone_from'] = (int) $src->getId(); return $v; },
            'extra' => function ($o) {
                if (!$o) return array('entries' => array(), 'bizhrs' => false);
                $ents = array();
                foreach (ScheduleEntry::objects()->filter(array('schedule_id' => $o->getId()))->order_by('sort', 'name') as $e)
                    $ents[] = array('id' => (int) $e->getId(), 'name' => (string) $e->getName(), 'desc' => html_entity_decode(strip_tags($e->getDesc()), ENT_QUOTES, 'UTF-8'), 'updated' => (string) Format::datetime($e->getUpdated()));
                $hol = array();
                if ($o->isBusinessHours()) foreach (HolidaysSchedule::getSchedules() as $h) $hol[] = array('id' => (int) $h->getId(), 'name' => (string) $h->getName(), 'n' => (int) $h->getNumEntries());
                return array('entries' => $ents, 'bizhrs' => (bool) $o->isBusinessHours(), 'holidays' => $hol, 'tz' => (string) $o->getTimezone());
            },
            'save' => function ($in, &$errors, $o) {
                $name = trim(mg_s($in, 'name')); $tz = mg_s($in, 'timezone');
                if ($name === '') $errors['name'] = __('This is a required field');
                elseif (($same = Schedule::getIdByName($name)) && (!$o || $same != $o->getId())) $errors['name'] = __('Name already in use');
                if ($tz !== '' && !in_array($tz, DateTimeZone::listIdentifiers(), true)) $errors['timezone'] = __('Selection required');
                $type = mg_s($in, 'type'); $src = null;
                if (!$o) {
                    if (!isset(Schedule::getTypes()[$type])) $errors['type'] = __('Selection required');
                    if (($cid = (int) mg_s($in, 'clone_from')) && ($src = Schedule::lookup($cid)) && !$errors && strcasecmp($src->getType(), $type))
                        $errors['type'] = sprintf(__('Type must be of %s to clone this Schedule'), $src->getTypeDesc());
                }
                if ($errors) return false;
                $hol = array(); foreach ((array) (isset($in['holidays']) ? $in['holidays'] : array()) as $h) if (is_numeric($h)) $hol[] = (int) $h;
                if ($o) {
                    foreach (array('name' => $name, 'timezone' => $tz ?: null, 'description' => mg_s($in, 'description')) as $k => $v) $o->set($k, $v);
                    if (!$o->save(true)) return false;
                    if ($o->isBusinessHours()) $o->saveConfiguration(array('holidays' => $hol));
                    return $o;
                }
                $s = Schedule::create(array('name' => $name, 'timezone' => $tz ?: null, 'description' => mg_s($in, 'description')));
                if (!$s) return false;
                $s->setFlag(Schedule::FLAG_BIZHRS, $type == 'bizhrs');
                if (!$s->save()) return false;
                if ($s->isBusinessHours()) $s->saveConfiguration(array('holidays' => $hol));
                if ($src) $s->cloneEntries($src);
                return $s;
            },
            'delete' => function ($o) { $id = (int) $o->getId(); if (!$o->delete()) return false; db_query('DELETE FROM ' . CONFIG_TABLE . ' WHERE namespace=' . db_input('schedule.' . $id)); return true; },
            'lookup' => function ($id) { return Schedule::lookup($id); },
        );

    case 'form':
        $sorts = array('name' => 'title', 'type' => 'type', 'updated' => 'updated');
        $builtin = array('U', 'T', 'A', 'C', 'O');
        return array('title' => __('Custom Forms'), 'add' => __('Add New Custom Form'), 'one' => 'selected custom form', 'many' => 'selected custom forms', 'what' => __('this custom form'), 'sorts' => $sorts, 'defsort' => 'type',
            'cols' => array(array('name', __('Name'), 'name'), array('type', __('Type'), 'type'), array('updated', __('Last Updated'), 'updated')),
            'query' => function () use ($builtin) { return DynamicForm::objects()->filter(array('type__in' => array_merge($builtin, array('G'))))->exclude(array('flags__hasbit' => DynamicForm::FLAG_DELETED)); },
            'row' => function ($o) use ($builtin) {
                return array('id' => (int) $o->get('id'), 'locked' => $o->get('type') != 'G' || !$o->isDeletable(), 'name' => (string) $o->get('title'), 'type' => in_array($o->get('type'), $builtin) ? __('Built-in Forms') : __('Custom Forms'), 'updated' => (string) Format::datetime($o->get('updated')));
            },
            'acts' => array(array('delete', __('Delete'), true, '1')),
            'fields' => function ($o) {
                return array(array('k' => 'title', 'label' => __('Title'), 'type' => 'text'), array('k' => 'instructions', 'label' => __('Instructions'), 'type' => 'rich'));
            },
            'values' => function ($o) { return $o ? array('title' => (string) $o->get('title'), 'instructions' => (string) $o->get('instructions'), 'notes' => (string) $o->get('notes')) : array('title' => '', 'instructions' => '', 'notes' => ''); },
            'extra' => function ($o) { return array('editor' => true, 'fields' => $o ? fe_rows($o->getDynamicFields()) : array(), 'types' => fe_types(), 'modes' => fe_modes(), 'isList' => false, 'notes' => true, 'newCount' => $o ? 2 : 4); },
            'save' => function ($in, &$errors, $o) {
                $form = $o ?: DynamicForm::create();
                if (trim(mg_s($in, 'title')) === '') $errors['title'] = sprintf(__('%s is required'), __('Title'));
                foreach (array('title', 'instructions', 'notes') as $k) if (isset($in[$k]) && !$errors) $form->set($k, mg_s($in, $k));
                $ops = array(); fe_apply($form, $in, false, $errors, $ops);
                if ($errors) return false;
                if (!$form->save(true)) return false;
                fe_commit($form, $ops);
                return $form;
            },
            'delete' => function ($o) { return $o->get('type') == 'G' && $o->isDeletable() && $o->delete(); },
            'lookup' => function ($id) { return DynamicForm::lookup($id); },
        );

    case 'list':
        $sorts = array('name' => 'name', 'created' => 'created', 'updated' => 'updated');
        return array('title' => __('Custom Lists'), 'add' => __('Add New Custom List'), 'one' => 'selected custom list', 'many' => 'selected custom lists', 'what' => __('this custom list'), 'sorts' => $sorts, 'defsort' => 'name',
            'cols' => array(array('name', __('List Name'), 'name'), array('created', __('Created'), 'created'), array('updated', __('Last Updated'), 'updated')),
            'query' => function () { return DynamicList::objects(); },
            'row' => function ($o) { return array('id' => (int) $o->getId(), 'locked' => !$o->isDeleteable(), 'name' => $o->getName() . ' (' . $o->getNumItems() . ')', 'created' => (string) Format::date($o->get('created')), 'updated' => (string) Format::datetime($o->get('updated'))); },
            'acts' => array(array('delete', __('Delete'), true, '1')),
            'fields' => function ($o) {
                $modes = DynamicList::sortModes();
                $ed = !$o || $o->isEditable();
                return array(
                    array('k' => 'name', 'label' => __('Name'), 'type' => $ed ? 'text' : 'readonly'),
                    array('k' => 'name_plural', 'label' => __('Plural Name'), 'type' => $ed ? 'text' : 'readonly'),
                    array('k' => 'sort_mode', 'label' => __('Sort Order'), 'type' => 'select', 'options' => mg_opts($modes, true)),
                    array('k' => 'notes', 'label' => __('Internal Notes'), 'type' => 'rich'));
            },
            'values' => function ($o) {
                if (!$o) return array('name' => '', 'name_plural' => '', 'sort_mode' => 'Alpha', 'notes' => '');
                return array('name' => (string) $o->getName(), 'name_plural' => (string) $o->get('name_plural'), 'sort_mode' => (string) $o->get('sort_mode'), 'notes' => (string) $o->get('notes'));
            },
            'extra' => function ($o) {
                if (!$o) return array('editor' => false);
                $f = $o->getForm();
                return array('editor' => true, 'fields' => $f ? fe_rows($f->getDynamicFields()) : array(), 'types' => fe_types(), 'modes' => array(), 'isList' => true, 'notes' => false, 'newCount' => 2,
                    'items' => true, 'abbrev' => (bool) $o->hasAbbrev(), 'allowAdd' => (bool) $o->allowAdd(), 'manual' => $o->getSortMode() == 'SortCol', 'plural' => (string) $o->getPluralName());
            },
            'save' => function ($in, &$errors, $o) {
                $vars = Format::htmlchars(array('name' => mg_s($in, 'name'), 'name_plural' => mg_s($in, 'name_plural'), 'sort_mode' => mg_s($in, 'sort_mode'), 'notes' => mg_s($in, 'notes')), true);
                if (!isset(DynamicList::sortModes()[mg_s($in, 'sort_mode')])) $vars['sort_mode'] = 'Alpha';
                if ($o) {
                    $form = $o->getForm(); $ops = array();
                    if ($form) fe_apply($form, $in, true, $errors, $ops);
                    if (!$o->update($vars, $errors) || $errors) return false;
                    if ($form) fe_commit($form, $ops);
                    return $o;
                }
                return DynamicList::add($vars, $errors);
            },
            'delete' => function ($o) { return $o->isDeleteable() && $o->delete(); },
            'lookup' => function ($id) { $l = DynamicList::lookup($id); return $l ? CustomListHandler::forList($l) : null; },
        );

    case 'filter':
        $sorts = array('name' => 'name', 'status' => 'isactive', 'order' => 'execorder', 'target' => 'target', 'created' => 'created', 'updated' => 'updated');
        $targets = Filter::getTargets();
        return array('title' => __('Ticket Filters'), 'add' => __('Add New Filter'), 'one' => 'selected ticket filter', 'many' => 'selected ticket filters', 'what' => __('this ticket filter'), 'sorts' => $sorts, 'defsort' => 'order',
            'cols' => array(array('name', __('Name'), 'name'), array('status', __('Status'), 'status'), array('order', __('Order'), 'order'), array('rules', __('Rules')), array('target', __('Target'), 'target'), array('created', __('Created'), 'created'), array('updated', __('Last Updated'), 'updated')),
            'query' => function () { return Filter::objects()->exclude(array('name' => 'SYSTEM BAN LIST')); },
            'row' => function ($o) use ($targets) {
                return array('id' => (int) $o->getId(), 'locked' => false, 'name' => (string) $o->name, 'status' => mg_badge($o->isActive(), __('Active'), __('Disabled')), 'order' => (string) $o->getExecOrder(), 'rules' => (string) $o->getNumRules(),
                    'target' => isset($targets[$o->target]) ? (string) $targets[$o->target] : (string) $o->target, 'created' => (string) Format::date($o->created), 'updated' => (string) Format::datetime($o->updated));
            },
            'acts' => array(array('enable', __('Enable')), array('disable', __('Disable'), true), array('delete', __('Delete'), true, '1')),
            'tabs' => array(array('rules', __('Filter Rules')), array('actions', __('Filter Actions')), array('notes', __('Internal Notes'))),
            'fields' => function ($o) use ($targets) {
                $tg = mg_opts($targets, true);
                $res = db_query('SELECT email_id,email,name FROM ' . EMAIL_TABLE . ' ORDER BY name');
                while ($res && (list($eid, $em, $nm) = db_fetch_row($res))) $tg[] = array('id' => (string) $eid, 'name' => $nm ? "$nm <$em>" : $em, 'group' => __('System Emails'));
                return array(
                    array('k' => 'name', 'label' => __('Filter Name'), 'type' => 'text'),
                    array('k' => 'execorder', 'label' => __('Execution Order'), 'type' => 'number', 'help' => '(1...99)'),
                    array('k' => 'stop_onmatch', 'label' => '', 'type' => 'check', 'text' => __('<strong>Stop</strong> processing further on match!')),
                    array('k' => 'isactive', 'label' => __('Filter Status'), 'type' => 'select', 'options' => array(array('id' => 1, 'name' => __('Active')), array('id' => 0, 'name' => __('Disabled'))), 'num' => true),
                    array('k' => 'target', 'label' => __('Target Channel'), 'type' => 'select', 'options' => $tg, 'none' => __('Select a Channel')),
                    array('k' => 'match_all_rules', 'label' => __('Rules Matching Criteria'), 'type' => 'select', 'options' => array(array('id' => 1, 'name' => __('Match All')), array('id' => 0, 'name' => __('Match Any'))), 'num' => true, 'help' => __('case-insensitive comparison'), 'tab' => 'rules'),
                    array('k' => 'notes', 'label' => __('Internal Notes'), 'type' => 'rich', 'tab' => 'notes'));
            },
            'values' => function ($o) {
                if (!$o) return array('name' => '', 'execorder' => '', 'stop_onmatch' => false, 'isactive' => 0, 'target' => '', 'match_all_rules' => 1, 'notes' => '', 'rules' => array(array('w' => '', 'h' => '0', 'v' => '')), 'actions' => array());
                $acts = array();
                foreach ($o->getActions() as $A) {
                    $impl = $A->getImpl(); $form = $impl->getConfigurationForm();
                    $acts[] = array('ref' => 'I' . $A->getId(), 'type' => (string) $impl->getType(), 'name' => (string) $impl->getName(), 'fields' => fb_fields($form), 'values' => fb_values($form));
                }
                $rules = $o->getRules();
                return array('name' => (string) $o->name, 'execorder' => (string) $o->execorder, 'stop_onmatch' => (bool) $o->stop_onmatch, 'isactive' => $o->isActive() ? 1 : 0,
                    'target' => $o->target == 'Email' && $o->getEmailId() ? (string) $o->getEmailId() : (string) $o->target, 'match_all_rules' => $o->match_all_rules ? 1 : 0, 'notes' => (string) $o->notes,
                    'rules' => $rules ?: array(array('w' => '', 'h' => '0', 'v' => '')), 'actions' => $acts);
            },
            'extra' => function ($o) {
                $groups = array();
                foreach (Filter::getSupportedMatches() as $g => $ms) { $items = array(); foreach ($ms as $k => $v) $items[] = array('id' => (string) $k, 'name' => (string) __($v)); $groups[] = array('group' => (string) __($g), 'items' => $items); }
                $types = array(); $existing = array();
                if ($o) foreach ($o->getActions() as $A) $existing[] = $A->type;
                foreach (FilterAction::allRegistered() as $g => $acts) foreach ($acts as $type => $name) {
                    $impl = FilterAction::lookupByType($type); $form = $impl->getConfigurationForm();
                    $multi = $impl->hasFlag(TriggerAction::FLAG_MULTI_USE);
                    $types[] = array('type' => (string) $type, 'name' => (string) $name, 'group' => (string) $g, 'multi' => (bool) $multi, 'fields' => fb_fields($form), 'values' => fb_values($form));
                }
                $mt = array(); foreach (Filter::getSupportedMatchTypes() as $k => $v) $mt[] = array('id' => (string) $k, 'name' => (string) $v);
                return array('matches' => $groups, 'matchTypes' => $mt, 'actionTypes' => $types);
            },
            'save' => function ($in, &$errors, $o) {
                $f = $o ?: new Filter();
                $vars = array('name' => trim(mg_s($in, 'name')), 'execorder' => trim(mg_s($in, 'execorder')), 'stop_onmatch' => mg_b($in, 'stop_onmatch') ? 1 : 0, 'isactive' => (int) mg_s($in, 'isactive'), 'target' => mg_s($in, 'target'),
                    'match_all_rules' => (int) mg_s($in, 'match_all_rules'), 'notes' => mg_s($in, 'notes'), 'rules' => array(), 'actions' => array());
                foreach ((array) (isset($in['rules']) ? $in['rules'] : array()) as $r) if (is_array($r)) $vars['rules'][] = array('w' => mg_s($r, 'w'), 'h' => mg_s($r, 'h'), 'v' => mg_s($r, 'v'));
                $checks = array();
                foreach ((array) (isset($in['actions']) ? $in['actions'] : array()) as $a) {
                    if (!is_array($a)) continue;
                    $ref = mg_s($a, 'ref');
                    if ($ref === '' || !in_array($ref[0], array('I', 'N', 'D'))) continue;
                    $vars['actions'][] = $ref;
                    if ($ref[0] === 'D') continue;
                    $fa = $ref[0] === 'N' ? null : FilterAction::lookup((int) substr($ref, 1));
                    $impl = $ref[0] === 'N' ? FilterAction::lookupByType(substr($ref, 1)) : ($fa ? $fa->getImpl() : null);
                    if (!$impl) continue;
                    $src = fb_source($impl->getConfigurationForm(), isset($a['values']) && is_array($a['values']) ? $a['values'] : (isset($a['cfg']) && is_array($a['cfg']) ? $a['cfg'] : array()));
                    if ($fa) $fa->_impl = null; // the form built above must not be reused: it was made without the request
                    if (isset($src['_field-checkboxes'])) { $checks = array_merge($checks, $src['_field-checkboxes']); unset($src['_field-checkboxes']); }
                    $vars += $src;
                }
                if ($checks) $vars['_field-checkboxes'] = $checks;
                // a field of the page is its own name too, so the request can be read either way
                $_POST = $vars;
                if (!$f->update($vars, $errors)) { if (!$errors) $errors['err'] = sprintf(__('Unable to update %s.'), __('this ticket filter')); return false; }
                return $f;
            },
            'delete' => function ($o) { return !$o->isSystemBanlist() && $o->delete(); },
            'lookup' => function ($id) { $f = Filter::lookup($id); return $f && !$f->isSystemBanlist() ? $f : null; },
            'enable' => function ($ids) { $n = 0; foreach (Filter::objects()->filter(array('id__in' => $ids)) as $F) { $F->isactive = 1; if ($F->save()) $n++; } return $n; },
            'disable' => function ($ids) { $n = 0; foreach (Filter::objects()->filter(array('id__in' => $ids)) as $F) { $F->isactive = 0; if ($F->save()) $n++; } return $n; },
        );

    case 'email':
        $sorts = array('email' => 'email', 'dept' => 'dept__name', 'priority' => 'priority__priority_desc', 'created' => 'created', 'updated' => 'updated');
        $mb = array('mailbox_host', 'mailbox_port', 'mailbox_folder', 'mailbox_protocol', 'mailbox_auth_bk', 'mailbox_active', 'mailbox_fetchfreq', 'mailbox_fetchmax', 'mailbox_postfetch', 'mailbox_archivefolder');
        $sm = array('smtp_active', 'smtp_host', 'smtp_port', 'smtp_auth_bk', 'smtp_allow_spoofing');
        $sys = __('System Default');
        return array('title' => __('Email Addresses'), 'add' => __('Add New Email'), 'one' => 'selected email', 'many' => 'selected emails', 'what' => __('this email'), 'sorts' => $sorts, 'defsort' => 'email',
            'cols' => array(array('email', __('Email'), 'email'), array('priority', __('Priority'), 'priority'), array('dept', __('Department'), 'dept'), array('created', __('Created'), 'created'), array('updated', __('Last Updated'), 'updated')),
            'query' => function () { return Email::objects()->select_related('dept', 'priority'); },
            'row' => function ($o) use ($cfg) {
                $def = $o->getId() == $cfg->getDefaultEmailId();
                $dept = $o->dept ? (string) $o->dept->getName() : ''; if ($o->dept_id == 0 || !$dept) $dept = ($d = $cfg->getDefaultDept()) ? (string) $d->getName() : '';
                $pri = $o->priority ? (string) $o->priority->getDesc() : ''; if (!$pri) $pri = ($c = $cfg->getDefaultPriority()) ? (string) $c->getDesc() : '';
                return array('id' => (int) $o->getId(), 'locked' => $def, 'email' => ($o->name ? $o->name . ' <' . $o->email . '>' : (string) $o->email) . ($def ? ' (' . __('Default') . ')' : ''),
                    'priority' => $pri, 'dept' => $dept, 'created' => (string) Format::date($o->created), 'updated' => (string) Format::datetime($o->updated));
            },
            'acts' => array(array('delete', __('Delete'), true, '1')),
            'tabs' => function ($o) { return $o ? array(array('account', __('Account')), array('mailbox', __('Remote Mailbox')), array('smtp', sprintf('%s (%s)', __('Outgoing'), __('SMTP')))) : null; },
            'fields' => function ($o) use ($sys) {
                $depts = array(); foreach ((array) Dept::getPublicDepartments() as $i => $n) $depts[] = array('id' => (int) $i, 'name' => (string) $n);
                if ($o && $o->dept_id && !isset(Dept::getPublicDepartments()[$o->dept_id]) && $o->dept) $depts[] = array('id' => (int) $o->dept_id, 'name' => (string) $o->dept->getName());
                $pri = array(); $r = db_query('SELECT priority_id, priority_desc FROM ' . PRIORITY_TABLE . ' ORDER BY priority_urgency DESC'); while ($r && ($x = db_fetch_row($r))) $pri[] = array('id' => (int) $x[0], 'name' => (string) $x[1]);
                $top = array(); foreach ((array) Topic::getHelpTopics() as $i => $n) $top[] = array('id' => (int) $i, 'name' => (string) $n);
                $f = array(
                    array('k' => 'email', 'label' => __('Email Address'), 'type' => 'text', 'tab' => 'account', 'help' => __('Changing Email Address will invalidates set Credentials')),
                    array('k' => 'name', 'label' => __('Email Name'), 'type' => 'text', 'tab' => 'account'),
                    array('k' => 'info1', 'label' => __('New Ticket Settings'), 'type' => 'info', 'tab' => 'account'),
                    array('k' => 'dept_id', 'label' => __('Department'), 'type' => 'select', 'options' => $depts, 'none' => $sys, 'num' => true, 'tab' => 'account'),
                    array('k' => 'priority_id', 'label' => __('Priority'), 'type' => 'select', 'options' => $pri, 'none' => $sys, 'num' => true, 'tab' => 'account'),
                    array('k' => 'topic_id', 'label' => __('Help Topic'), 'type' => 'select', 'options' => $top, 'none' => $sys, 'num' => true, 'tab' => 'account'),
                    array('k' => 'noautoresp', 'label' => __('Auto-Response'), 'type' => 'check', 'text' => sprintf(__('<strong>Disable</strong> for %s'), __('this email')), 'tab' => 'account'),
                    array('k' => 'notes', 'label' => __('Internal Notes'), 'type' => 'rich', 'tab' => 'account'));
                if (!$o) return $f;
                $auths = array(); foreach (Email::getSupportedAuthTypes() as $k => $v) $auths[] = array('id' => (string) $k, 'name' => (string) $v);
                $sauths = array(); foreach (Email::getSupportedSMTPAuthTypes() as $k => $v) $sauths[] = array('id' => (string) $k, 'name' => (string) $v);
                $protos = array(); foreach (Email::mailboxProtocols() as $k => $v) $protos[] = array('id' => (string) $k, 'name' => (string) $v);
                $post = array(array('id' => 'archive', 'name' => sprintf('%s - %s', __('Archive'), __('Move to folder'))), array('id' => 'delete', 'name' => __('Delete emails')), array('id' => 'nothing', 'name' => sprintf('%s (%s)', __('Do Nothing'), __('not recommended'))));
                $on = array(array('id' => 1, 'name' => __('Enable')), array('id' => 0, 'name' => __('Disable')));
                return array_merge($f, array(
                    array('k' => 'mailbox_host', 'label' => __('Hostname'), 'type' => 'text', 'tab' => 'mailbox'),
                    array('k' => 'mailbox_port', 'label' => __('Port Number'), 'type' => 'number', 'tab' => 'mailbox'),
                    array('k' => 'mailbox_folder', 'label' => __('Mail Folder'), 'type' => 'text', 'tab' => 'mailbox', 'help' => 'INBOX'),
                    array('k' => 'mailbox_protocol', 'label' => __('Protocol'), 'type' => 'select', 'options' => $protos, 'none' => __('Select protocol'), 'tab' => 'mailbox'),
                    array('k' => 'mailbox_auth_bk', 'label' => __('Authentication'), 'type' => 'auth', 'options' => $auths, 'none' => __('Select Type'), 'tab' => 'mailbox', 'account' => 'mailbox'),
                    array('k' => 'info2', 'label' => __('Email Fetching'), 'type' => 'info', 'tab' => 'mailbox'),
                    array('k' => 'mailbox_active', 'label' => __('Status'), 'type' => 'select', 'options' => $on, 'num' => true, 'tab' => 'mailbox'),
                    array('k' => 'mailbox_fetchfreq', 'label' => __('Fetch Frequency'), 'type' => 'number', 'tab' => 'mailbox', 'help' => __('minutes')),
                    array('k' => 'mailbox_fetchmax', 'label' => __('Emails Per Fetch'), 'type' => 'number', 'tab' => 'mailbox'),
                    array('k' => 'mailbox_postfetch', 'label' => __('Fetched Emails'), 'type' => 'select', 'options' => $post, 'none' => __('Select Action'), 'tab' => 'mailbox'),
                    array('k' => 'mailbox_archivefolder', 'label' => __('Archive'), 'type' => 'text', 'tab' => 'mailbox', 'when' => array('mailbox_postfetch', 'archive')),
                    array('k' => 'smtp_active', 'label' => __('Status'), 'type' => 'select', 'options' => $on, 'num' => true, 'tab' => 'smtp'),
                    array('k' => 'smtp_host', 'label' => __('Hostname'), 'type' => 'text', 'tab' => 'smtp'),
                    array('k' => 'smtp_port', 'label' => __('Port Number'), 'type' => 'number', 'tab' => 'smtp'),
                    array('k' => 'smtp_auth_bk', 'label' => __('Authentication'), 'type' => 'auth', 'options' => $sauths, 'none' => __('Select Type'), 'tab' => 'smtp', 'account' => 'smtp'),
                    array('k' => 'smtp_allow_spoofing', 'label' => __('Header Spoofing'), 'type' => 'check', 'text' => __('Allow for this Email'), 'tab' => 'smtp')));
            },
            'values' => function ($o) use ($mb, $sm) {
                if (!$o) return array('email' => '', 'name' => '', 'dept_id' => 0, 'priority_id' => 0, 'topic_id' => 0, 'noautoresp' => false, 'notes' => '');
                $i = $o->getInfo();
                $v = array('email' => (string) $o->email, 'name' => (string) $o->name, 'dept_id' => (int) $o->dept_id, 'priority_id' => (int) $o->priority_id, 'topic_id' => (int) $o->topic_id, 'noautoresp' => (bool) $o->noautoresp, 'notes' => (string) $o->notes);
                foreach (array_merge($mb, $sm) as $k) $v[$k] = isset($i[$k]) ? $i[$k] : '';
                foreach (array('mailbox_active', 'smtp_active') as $k) $v[$k] = !empty($i[$k]) ? 1 : 0;
                $v['smtp_allow_spoofing'] = !empty($i['smtp_allow_spoofing']);
                foreach (array('mailbox_port', 'mailbox_fetchfreq', 'mailbox_fetchmax', 'smtp_port') as $k) $v[$k] = $v[$k] ? (string) $v[$k] : '';
                return $v;
            },
            'save' => function ($in, &$errors, $o) use ($mb, $sm) {
                $new = !$o; $e = $o ?: Email::create();
                $v = array('id' => $new ? 0 : $e->getId(), 'email' => mg_s($in, 'email'), 'name' => mg_s($in, 'name'), 'dept_id' => (int) mg_s($in, 'dept_id'), 'priority_id' => (int) mg_s($in, 'priority_id'),
                    'topic_id' => (int) mg_s($in, 'topic_id'), 'noautoresp' => mg_b($in, 'noautoresp') ? 1 : 0, 'notes' => mg_s($in, 'notes'));
                if (!$new) {
                    foreach (array_merge($mb, $sm) as $k) $v[$k] = mg_s($in, $k);
                    if (mg_b($in, 'smtp_allow_spoofing')) $v['smtp_allow_spoofing'] = 1; else unset($v['smtp_allow_spoofing']);
                }
                if (!$e->update($v, $errors)) { if (!$errors) $errors['err'] = sprintf(__('Unable to update %s.'), __('this email')); return false; }
                return $e;
            },
            'delete' => function ($o) use ($cfg) { return $o->getId() != $cfg->getDefaultEmailId() && $o->delete(); },
            'lookup' => function ($id) { return Email::lookup($id); },
            'enable' => function ($ids) { return 0; },
            'disable' => function ($ids) { return 0; },
        );

    case 'ban':
        require_once(INCLUDE_DIR.'class.banlist.php');
        $bf = Banlist::getFilter();
        $fid = $bf ? (int) $bf->getId() : 0;
        $sorts = array('email' => 'val', 'status' => 'isactive', 'created' => 'created', 'updated' => 'updated');
        return array('title' => __('Banned Email Addresses'), 'add' => __('Ban New Email'), 'one' => 'selected ban rule', 'many' => 'selected ban rules', 'what' => __('this ban rule'), 'sorts' => $sorts, 'defsort' => 'email',
            'cols' => array(array('email', __('Email Address'), 'email'), array('status', __('Ban Status'), 'status'), array('created', __('Date Added'), 'created'), array('updated', __('Last Updated'), 'updated')),
            'query' => function () use ($fid) { return FilterRule::objects()->filter(array('filter_id' => $fid)); },
            'row' => function ($o) { return array('id' => (int) $o->getId(), 'locked' => false, 'email' => (string) $o->val, 'status' => mg_badge($o->isActive(), __('Active'), __('Disabled')), 'created' => (string) Format::date($o->created), 'updated' => (string) Format::datetime($o->updated)); },
            'acts' => array(array('enable', __('Enable')), array('disable', __('Disable'), true), array('delete', __('Remove'), true, '1')),
            'fields' => function ($o) use ($mg_status) {
                return array(
                    array('k' => 'val', 'label' => __('Email Address'), 'type' => 'text'),
                    array('k' => 'isactive', 'label' => __('Status'), 'type' => 'select', 'options' => array(array('id' => 1, 'name' => __('Active')), array('id' => 0, 'name' => __('Disabled'))), 'num' => true),
                    array('k' => 'notes', 'label' => __('Internal Notes'), 'type' => 'textarea'));
            },
            'values' => function ($o) {
                if (!$o) return array('val' => '', 'isactive' => 1, 'notes' => '');
                return array('val' => (string) $o->val, 'isactive' => $o->isActive() ? 1 : 0, 'notes' => (string) $o->notes);
            },
            'save' => function ($in, &$errors, $o) use ($bf) {
                if (!$bf) { $errors['err'] = sprintf(__('%s: Unknown or invalid'), __('ban list')); return false; }
                $val = trim(mg_s($in, 'val'));
                if (!$val || !Validator::is_email($val)) { $errors['err'] = $errors['val'] = __('Valid email address is required'); return false; }
                if ($o) {
                    $vars = array('what' => 'email', 'how' => 'equal', 'val' => $val, 'filter_id' => $bf->getId(), 'isactive' => (int) mg_s($in, 'isactive'), 'notes' => mg_s($in, 'notes'));
                    return $o->update($vars, $errors) ? $o : false;
                }
                if (BanList::includes($val)) { $errors['err'] = $errors['val'] = __('Email already in the ban list'); return false; }
                if ($bf->addRule('email', 'equal', $val, array('isactive' => (int) mg_s($in, 'isactive'), 'notes' => mg_s($in, 'notes')))) return 1;
                $errors['err'] = sprintf('%s %s', sprintf(__('Error creating %s.'), __('ban rule')), __('Please try again!'));
                return false;
            },
            'delete' => function ($o) use ($fid) { return $o->getFilterId() == $fid && $o->delete(); },
            'lookup' => function ($id) use ($fid) { return FilterRule::lookup(array('id' => $id, 'filter_id' => $fid)); },
            'enable' => function ($ids) use ($fid) { return FilterRule::objects()->filter(array('filter_id' => $fid, 'id__in' => $ids))->update(array('isactive' => 1)); },
            'disable' => function ($ids) use ($fid) { return FilterRule::objects()->filter(array('filter_id' => $fid, 'id__in' => $ids))->update(array('isactive' => 0)); },
        );

    case 'tplset':
        require_once(INCLUDE_DIR.'class.template.php');
        $on = array(array('id' => 1, 'name' => __('Active')), array('id' => 0, 'name' => __('Disabled')));
        return array('title' => __('Email Template Sets'), 'add' => __('Add New Template Set'), 'one' => 'selected template set', 'many' => 'selected template sets', 'what' => __('this template set'), 'sorts' => array('name' => 'name'), 'defsort' => 'name',
            'cols' => array(array('name', __('Name')), array('status', __('Status')), array('inuse', __('In-Use')), array('created', __('Date Added')), array('updated', __('Last Updated'))),
            'all' => function () {
                $o = array();
                $res = db_query('SELECT tpl.tpl_id FROM ' . EMAIL_TEMPLATE_GRP_TABLE . ' tpl ORDER BY tpl.name');
                while ($res && ($r = db_fetch_row($res))) if (($g = EmailTemplateGroup::lookup($r[0]))) $o[] = $g;
                return $o;
            },
            'row' => function ($o) use ($cfg) {
                $def = $cfg->getDefaultTemplateId() == $o->getId();
                $h = $o->getInfo();
                return array('id' => (int) $o->getId(), 'locked' => $def, 'name' => (string) $o->getName() . ($def ? ' (' . __('System Default') . ')' : ''), 'status' => mg_badge($o->isEnabled(), __('Active'), __('Disabled')), 'inuse' => $o->isInUse() ? __('Yes') : __('No'),
                    'created' => (string) Format::date($h['created']), 'updated' => (string) Format::datetime($h['updated']));
            },
            'acts' => array(array('enable', __('Enable')), array('disable', __('Disable'), true), array('delete', __('Delete'), true, '1')),
            'fields' => function ($o) use ($on) {
                $f = array(array('k' => 'name', 'label' => __('Name'), 'type' => 'text'), array('k' => 'isactive', 'label' => __('Status'), 'type' => 'select', 'options' => $on, 'num' => true));
                if ($o) { $f[] = array('k' => 'lang', 'label' => __('Language'), 'type' => 'readonly'); }
                else {
                    $sets = array(); $r = db_query('SELECT tpl_id,name FROM ' . EMAIL_TEMPLATE_GRP_TABLE . ' ORDER BY name'); while ($r && ($x = db_fetch_row($r))) $sets[] = array('id' => (int) $x[0], 'name' => (string) $x[1]);
                    $langs = array(); foreach (Internationalization::availableLanguages() as $l) $langs[] = array('id' => (string) $l['code'], 'name' => (string) Internationalization::getLanguageDescription($l['code']));
                    $f[] = array('k' => 'tpl_id', 'label' => __('Template Set To Clone'), 'type' => 'select', 'options' => $sets, 'none' => __('Stock Templates'), 'num' => true);
                    $f[] = array('k' => 'lang_id', 'label' => __('Language'), 'type' => 'select', 'options' => $langs, 'when' => array('tpl_id', 0));
                }
                $f[] = array('k' => 'notes', 'label' => __('Internal Notes'), 'type' => 'rich');
                return $f;
            },
            'values' => function ($o) use ($cfg) {
                if (!$o) return array('name' => '', 'isactive' => 0, 'tpl_id' => 0, 'lang_id' => (string) $cfg->getPrimaryLanguage(), 'notes' => '');
                $h = $o->getInfo();
                return array('name' => (string) $o->getName(), 'isactive' => $o->isEnabled() ? 1 : 0, 'lang' => (string) Internationalization::getLanguageDescription($o->getLanguage()), 'notes' => (string) (isset($h['notes']) ? $h['notes'] : ''));
            },
            'extra' => function ($o) {
                if (!$o) return array('templates' => array());
                $impl = $o->getTemplates(); $names = EmailTemplateGroup::$all_names; $groups = EmailTemplateGroup::$all_groups;
                uasort($names, function ($a, $b) { return strcmp($a['group'] . $a['name'], $b['group'] . $b['name']); });
                $out = array();
                foreach ($names as $cn => $i) {
                    if (empty($i['name'])) continue;
                    $g = isset($groups[$i['group']]) ? __($groups[$i['group']]) : $i['group'];
                    $out[] = array('group' => (string) $g, 'code' => (string) $cn, 'name' => (string) __($i['name']), 'desc' => (string) __($i['desc']), 'updated' => isset($impl[$cn]) ? (string) Format::datetime($impl[$cn]->getLastUpdated()) : '');
                }
                return array('templates' => $out);
            },
            'save' => function ($in, &$errors, $o) {
                $v = array('name' => mg_s($in, 'name'), 'isactive' => (int) mg_s($in, 'isactive'), 'notes' => mg_s($in, 'notes'));
                if ($o) {
                    $v['tpl_id'] = $o->getId();
                    if (!$o->update($v, $errors)) return false;
                    return $o;
                }
                $v['tpl_id'] = (int) mg_s($in, 'tpl_id'); $v['lang_id'] = mg_s($in, 'lang_id');
                if (!($n = EmailTemplateGroup::add($v, $errors))) return false;
                return $n;
            },
            'delete' => function ($o) { return !$o->isInUse() && $o->delete(); },
            'lookup' => function ($id) { return EmailTemplateGroup::lookup($id); },
            'enable' => function ($ids) { $n = 0; foreach ($ids as $i) if (($t = EmailTemplateGroup::lookup($i)) && $t->enable()) { $n++; $type = array('type' => 'edited', 'status' => 'Enabled'); Signal::send('object.edited', $t, $type); } return $n; },
            'disable' => function ($ids) { $n = 0; foreach ($ids as $i) if (($t = EmailTemplateGroup::lookup($i)) && !$t->isInUse() && $t->disable()) { $n++; $type = array('type' => 'edited', 'status' => 'Disabled'); Signal::send('object.edited', $t, $type); } return $n; },
        );

    case 'emailtest':
        return array('title' => __('Test Outgoing Email'), 'add' => __('Test Outgoing Email'), 'one' => 'email', 'many' => 'emails', 'what' => __('this email'), 'sorts' => array('x' => 'x'), 'defsort' => 'x', 'cols' => array(), 'acts' => array(),
            'done' => '',
            'fields' => function ($o) {
                $from = array(); $r = Email::objects()->values_flat('email_id', 'email', 'name', 'smtp__active')->order_by('name');
                foreach ($r as $row) { list($id, $em, $nm, $smtp) = $row; $from[] = array('id' => (int) $id, 'name' => ($nm ? "$nm <$em>" : $em) . ($smtp ? ' (' . __('SMTP') . ')' : '')); }
                return array(
                    array('k' => 'info', 'label' => strip_tags(__('Use the following form to test whether your <strong>Outgoing Email</strong> settings are properly established.')), 'type' => 'info'),
                    array('k' => 'email_id', 'label' => __('From'), 'type' => 'select', 'options' => $from, 'none' => __('Select FROM Email'), 'num' => true),
                    array('k' => 'email', 'label' => __('To'), 'type' => 'text'),
                    array('k' => 'subj', 'label' => __('Subject'), 'type' => 'text'),
                    array('k' => 'body', 'label' => __('Message'), 'type' => 'rich', 'help' => __('email message to send.')));
            },
            'values' => function ($o) { return array('email_id' => 0, 'email' => '', 'subj' => 'osTicket test email', 'body' => ''); },
            'save' => function ($in, &$errors, $o) {
                $email = null;
                if (!mg_s($in, 'email_id') || !($email = Email::lookup((int) mg_s($in, 'email_id')))) $errors['email_id'] = __('Select from email address');
                if (!mg_s($in, 'email') || !Validator::is_valid_email(mg_s($in, 'email'))) $errors['email'] = __('Valid recipient email address required');
                if (!mg_s($in, 'subj')) $errors['subj'] = __('Subject required');
                if (!mg_s($in, 'body')) $errors['body'] = __('Message required');
                if ($errors || !$email) return false;
                if (!$email->send(mg_s($in, 'email'), mg_s($in, 'subj'), Format::sanitize(mg_s($in, 'body')), null, array('reply-tag' => false))) { $errors['err'] = sprintf('%s - %s', __('Error sending email'), __('Please try again!')); return false; }
                Draft::deleteForNamespace('email.diag');
                return 1;
            },
            'lookup' => function ($id) { return null; },
        );

    case 'webhook': return st_webhook();
    case 'queue': return st_queue();
    case 'setemails': case 'setkb': case 'setusers': case 'setagents': case 'settasks': case 'setsystem': case 'settickets': case 'setpages':
        return st_res($name);

    case 'plugin':
        global $ost;
        return array('title' => __('Installed Plugins'), 'add' => __('Add New Plugin'), 'one' => 'selected plugin', 'many' => 'selected plugins', 'what' => __('Plugin'), 'sorts' => array('name' => 'name'), 'defsort' => 'name',
            'cols' => array(array('name', sprintf('%s (%s)', __('Plugin Name'), __('Instances'))), array('version', __('Version')), array('status', __('Status')), array('installed', __('Date Installed'))),
            'all' => function () use ($ost) { $o = array(); foreach ($ost->plugins->allInstalled() as $p) if ($p instanceof Plugin) $o[] = $p; return $o; },
            'row' => function ($o) { return array('id' => (int) $o->getId(), 'locked' => false, 'name' => sprintf('%s (%d)', $o->getName(), $o->getNumInstances()) . ($o->isDefunct() ? ' (' . __('defunct — missing') . ')' : ''), 'version' => (string) $o->getVersion(),
                'status' => mg_badge($o->isActive(), __('Enabled'), __('Disabled')), 'installed' => (string) Format::datetime($o->getInstallDate())); },
            'acts' => array(array('enable', __('Enable')), array('disable', __('Disable'), true), array('delete', __('Delete'), true, '1')),
            'fields' => function ($o) use ($mg_status) {
                return array(
                    array('k' => 'info', 'label' => __('Plugin Information'), 'type' => 'info', 'text' => $o ? sprintf('%s %s — %s %s', __('Version'), $o->getVersion(), __('Installed'), Format::datetime($o->getInstallDate())) : ''),
                    array('k' => 'isactive', 'label' => __('Status'), 'type' => 'select', 'options' => array(array('id' => 1, 'name' => __('Active')), array('id' => 0, 'name' => __('Disabled'))), 'num' => true),
                    array('k' => 'notes', 'label' => __('Internal Notes'), 'type' => 'textarea', 'help' => __('Plugin description and instructions')));
            },
            'values' => function ($o) { return array('name' => (string) $o->getName(), 'isactive' => $o->isActive() ? 1 : 0, 'notes' => (string) $o->getNotes()); },
            'available' => function () { global $ost; $installed = $ost->plugins->allInstalled(); $o = array(); foreach ($ost->plugins->allInfos() as $i) { if (isset($installed[$i['install_path']])) continue; $o[] = array('path' => (string) $i['install_path'], 'name' => (string) $i['name'], 'description' => (string) ($i['description'] ?? ''), 'version' => (string) $i['version'], 'ok' => isset($i['ost_version']) ? (bool) PluginManager::isCompatible($i['ost_version']) : true, 'need' => (string) ($i['ost_version'] ?? '')); } return $o; },
            'extra' => function ($o) {
                $inst = array();
                if ($o) foreach ($o->getInstances() as $i) $inst[] = array('id' => (int) $i->getId(), 'name' => (string) $i->getName(), 'enabled' => (bool) $i->isEnabled());
                return array('instances' => $inst, 'warn' => $o && !$o->isCompatible() ? sprintf('%s osTicket v%s+', __('Plugin Requires'), $o->getosTicketVersion()) : '');
            },
            'save' => function ($in, &$errors, $o) { if (!$o) { $errors['err'] = __('Use the list of available plugins to install one.'); return false; } return $o->update(array('isactive' => (int) mg_s($in, 'isactive'), 'notes' => mg_s($in, 'notes')), $errors) ? $o : false; },
            'delete' => function ($o) { $e = array(); return $o->uninstall($e); },
            'lookup' => function ($id) { return PluginManager::lookup((int) $id); },
            'enable' => function ($ids) { $n = Plugin::objects()->filter(array('id__in' => $ids))->update(array('isactive' => 1)); PluginManager::clearCache(); return $n; },
            'disable' => function ($ids) { $n = Plugin::objects()->filter(array('id__in' => $ids))->update(array('isactive' => 0)); PluginManager::clearCache(); return $n; },
        );

    case 'topic':
        $sorts = array('name' => 'topic', 'status' => 'flags', 'type' => 'ispublic', 'priority' => 'priority_id', 'dept' => 'dept_id', 'updated' => 'updated', 'created' => 'created');
        return array('title' => __('Help Topics'), 'add' => __('Add New Help Topic'), 'one' => 'selected help topic', 'many' => 'selected help topics', 'what' => __('this help topic'), 'sorts' => $sorts, 'defsort' => 'name',
            'cols' => array(array('name', __('Help Topic'), 'name'), array('status', __('Status'), 'status'), array('type', __('Type'), 'type'), array('priority', __('Priority')), array('dept', __('Department')), array('updated', __('Last Updated'), 'updated'), array('created', __('Date Added'), 'created')),
            'query' => function () { return Topic::objects(); },
            'row' => function ($o) use ($cfg) {
                $d = $o->getDeptId() ? Dept::getNameById($o->getDeptId()) : '';
                $pr = $o->getPriorityId() ? Priority::lookup($o->getPriorityId()) : null;
                return array('id' => (int) $o->getId(), 'locked' => false, 'name' => (string) Topic::getTopicName($o->getId()) . ($o->getId() == $cfg->getDefaultTopicId() ? ' (' . __('Default') . ')' : ''),
                    'status' => mg_badge($o->isActive(), __($o->getStatus()), __($o->getStatus())), 'type' => $o->isPublic() ? __('Public') : __('Private'),
                    'priority' => $pr ? (string) $pr->getDesc() : '—', 'dept' => (string) ($d ?: '—'), 'updated' => (string) Format::datetime($o->updated), 'created' => (string) Format::datetime($o->created));
            },
            'acts' => array(array('enable', __('Enable')), array('disable', __('Disable'), true), array('archive', __('Archive'), true), array('delete', __('Delete'), true, '1')),
            'tabs' => array(array('info', __('Help Topic Information')), array('new', __('New ticket options')), array('forms', __('Forms'))),
            'fields' => function ($o) {
                $parents = array(); foreach (Topic::getAllHelpTopics() as $tid => $nm) if (!$o || $tid != $o->getId()) $parents[$tid] = $nm;
                $depts = Dept::getDepartments(array('activeonly' => true));
                $seq = array(array('id' => 0, 'name' => __('Random'))); foreach (Sequence::objects() as $s) $seq[] = array('id' => (int) $s->id, 'name' => (string) $s->name);
                $st = array(); foreach (TicketStatusList::getStatuses(array('states' => array('open'))) as $x) $st[] = array('id' => (int) $x->getId(), 'name' => (string) $x->getName() . ($x->isEnabled() ? '' : ' ' . __('(disabled)')));
                $pg = array(); if (($pages = Page::getActiveThankYouPages())) foreach ($pages as $pp) $pg[] = array('id' => (int) $pp->getId(), 'name' => (string) $pp->getName());
                $asg = array(); foreach (Staff::getStaffMembers() as $id => $nm) $asg[] = array('id' => 's' . $id, 'name' => (string) $nm, 'group' => sprintf(__('Agents (%d)'), count(Staff::getStaffMembers())));
                foreach (Team::getTeams() as $id => $nm) $asg[] = array('id' => 't' . $id, 'name' => (string) $nm, 'group' => sprintf(__('Teams (%d)'), count(Team::getTeams())));
                return array(
                    array('k' => 'not_selectable', 'label' => __('Not selectable for ticket'), 'type' => 'check', 'tab' => 'info', 'text' => __('Not selectable for ticket'), 'help' => __('Only used as a parent of other topics')),
                    array('k' => 'topic', 'label' => __('Topic'), 'type' => 'text', 'tab' => 'info'),
                    array('k' => 'status', 'label' => __('Status'), 'type' => 'select', 'tab' => 'info', 'options' => array(array('id' => 'active', 'name' => __('Active')), array('id' => 'disabled', 'name' => __('Disabled')), array('id' => 'archived', 'name' => __('Archived')))),
                    array('k' => 'ispublic', 'label' => __('Type'), 'type' => 'select', 'tab' => 'info', 'num' => true, 'options' => array(array('id' => 1, 'name' => __('Public')), array('id' => 0, 'name' => __('Private/Internal')))),
                    array('k' => 'topic_pid', 'label' => __('Parent Topic'), 'type' => 'select', 'tab' => 'info', 'options' => mg_opts($parents), 'none' => __('Top-Level Topic'), 'num' => true),
                    array('k' => 'notes', 'label' => __('Internal Notes'), 'type' => 'textarea', 'tab' => 'info'),
                    array('k' => 'dept_id', 'label' => __('Department'), 'type' => 'select', 'tab' => 'new', 'options' => mg_opts($depts), 'none' => __('System Default'), 'num' => true),
                    array('k' => 'custom-numbers', 'label' => __('Ticket Number Format'), 'type' => 'select', 'tab' => 'new', 'num' => true, 'options' => array(array('id' => 0, 'name' => __('System Default')), array('id' => 1, 'name' => __('Custom')))),
                    array('k' => 'number_format', 'label' => __('Format'), 'type' => 'text', 'tab' => 'new', 'when' => array('custom-numbers', 1), 'help' => __('e.g.') . ' ######'),
                    array('k' => 'sequence_id', 'label' => __('Sequence'), 'type' => 'select', 'tab' => 'new', 'options' => $seq, 'num' => true, 'when' => array('custom-numbers', 1)),
                    array('k' => 'status_id', 'label' => __('Status'), 'type' => 'select', 'tab' => 'new', 'options' => $st, 'none' => __('System Default'), 'num' => true),
                    array('k' => 'priority_id', 'label' => __('Priority'), 'type' => 'select', 'tab' => 'new', 'options' => mg_opts(Priority::getPriorities()), 'none' => __('System Default'), 'num' => true),
                    array('k' => 'sla_id', 'label' => __('SLA Plan'), 'type' => 'select', 'tab' => 'new', 'options' => mg_opts(SLA::getSLAs()), 'none' => __('System Default'), 'num' => true),
                    array('k' => 'page_id', 'label' => __('Thank-You Page'), 'type' => 'select', 'tab' => 'new', 'options' => $pg, 'none' => __('System Default'), 'num' => true),
                    array('k' => 'assign', 'label' => __('Auto-assign To'), 'type' => 'select', 'tab' => 'new', 'options' => $asg, 'none' => __('Unassigned'), 'zero' => '0'),
                    array('k' => 'noautoresp', 'label' => __('Auto-Response'), 'type' => 'check', 'tab' => 'new', 'text' => __('<strong>Disable</strong> new ticket auto-response')));
            },
            'values' => function ($o) {
                if (!$o) { $df = array(); foreach (TicketForm::objects() as $f) $df[] = (int) $f->get('id');
                  return array('not_selectable' => false, 'topic' => '', 'status' => 'active', 'ispublic' => 1, 'topic_pid' => 0, 'notes' => '', 'dept_id' => 0, 'custom-numbers' => 0, 'number_format' => '', 'sequence_id' => 0, 'status_id' => 0, 'priority_id' => 0, 'sla_id' => 0, 'page_id' => 0, 'assign' => '0', 'noautoresp' => false,
                    'forms' => $df, 'fields' => array()); }
                $i = $o->getInfo();
                $forms = array(); $enabled = array();
                foreach ($o->getForms() as $F) { $forms[] = (int) $F->id; foreach ($F->getDynamicFields() as $f) if (!$f->_disabled) $enabled[] = (int) $f->get('id'); }
                return array('not_selectable' => (bool) $o->get('not_selectable'), 'topic' => (string) $o->topic, 'status' => strtolower((string) $o->getStatus()), 'ispublic' => (int) (bool) $o->ispublic, 'topic_pid' => (int) $o->getPid(), 'notes' => (string) $o->notes,
                    'dept_id' => (int) $o->dept_id, 'custom-numbers' => (int) (bool) $i['custom-numbers'], 'number_format' => (string) $o->number_format, 'sequence_id' => (int) $o->sequence_id, 'status_id' => (int) $o->status_id, 'priority_id' => (int) $o->priority_id,
                    'sla_id' => (int) $o->sla_id, 'page_id' => (int) $o->page_id, 'assign' => $o->staff_id ? 's' . $o->staff_id : ($o->team_id ? 't' . $o->team_id : '0'), 'noautoresp' => (bool) $o->noautoresp, 'forms' => $forms, 'fields' => $enabled);
            },
            'extra' => function ($o) {
                // every form that may be attached, and the fields of the forms already attached
                $all = array();
                foreach (DynamicForm::objects()->filter(array('type' => 'G'))->exclude(array('flags__hasbit' => DynamicForm::FLAG_DELETED))->order_by('title') as $F)
                    $all[(int) $F->get('id')] = array('id' => (int) $F->get('id'), 'title' => (string) $F->getLocal('title'), 'fields' => ad_form_fields($F, array()));
                $forms = $o ? $o->getForms() : TicketForm::objects();
                foreach ($forms as $F) {
                    $dis = array();
                    if ($o) foreach ($F->getDynamicFields() as $f) if ($f->_disabled) $dis[] = (int) $f->get('id');
                    $all[(int) $F->get('id')] = array('id' => (int) $F->get('id'), 'title' => (string) $F->getLocal('title'), 'fields' => ad_form_fields($F, $dis), 'type' => (string) $F->get('type'));
                }
                return array('forms' => array_values($all));
            },
            'save' => function ($in, &$errors, $o) {
                $new = !$o; $o = $o ?: Topic::create();
                $v = array('id' => $new ? '' : $o->getId(), 'topic' => mg_s($in, 'topic'), 'status' => mg_s($in, 'status') ?: 'active', 'ispublic' => (int) mg_s($in, 'ispublic'), 'topic_pid' => (int) mg_s($in, 'topic_pid'), 'notes' => mg_s($in, 'notes'),
                    'dept_id' => (int) mg_s($in, 'dept_id'), 'custom-numbers' => (int) mg_s($in, 'custom-numbers'), 'number_format' => mg_s($in, 'number_format'), 'sequence_id' => (int) mg_s($in, 'sequence_id'),
                    'status_id' => (int) mg_s($in, 'status_id'), 'priority_id' => (int) mg_s($in, 'priority_id'), 'sla_id' => (int) mg_s($in, 'sla_id'), 'page_id' => (int) mg_s($in, 'page_id'), 'assign' => mg_s($in, 'assign'),
                    'not_selectable' => mg_b($in, 'not_selectable') ? 1 : 0,
                    'forms' => array_map('intval', (array) (isset($in['forms']) ? $in['forms'] : array())), 'fields' => array_map('intval', (array) (isset($in['fields']) ? $in['fields'] : array())));
                if (mg_b($in, 'noautoresp')) $v['noautoresp'] = 1;
                if (!$o->update($v, $errors)) return false;
                return $o;
            },
            'delete' => function ($o) use ($cfg) { return $o->getId() != $cfg->getDefaultTopicId() && $o->delete(); },
            'lookup' => function ($id) { return Topic::lookup($id); },
            'enable' => function ($ids) { return mg_topic_flags($ids, 'enable'); },
            'disable' => function ($ids) { return mg_topic_flags($ids, 'disable'); },
            'archive' => function ($ids) { return mg_topic_flags($ids, 'archive'); },
        );
    }
    app_json(array('error' => 'route', 'message' => 'Unknown resource'), 404);
}


/* ---- plugins: install, and the instances of a plugin with their settings ---- */
if ($route === 'manageplugininstall') {
    if ($_SERVER['REQUEST_METHOD'] !== 'POST') app_json(array('error' => 'method', 'message' => 'POST required'), 405);
    $in = app_body();
    if (!($p = $ost->plugins->install(mg_s($in, 'path')))) app_json(array('error' => 'invalid', 'message' => sprintf(__('Unable to add %s.'), __('Plugin'))), 422);
    app_json(array('ok' => true, 'id' => (int) $p->getId(), 'message' => sprintf(__('Successfully installed %s'), __('a plugin'))));
}
if (in_array($route, array('manageplugininstance', 'managepluginsaveinstance', 'managepluginmass'))) {
    $in = $route === 'manageplugininstance' ? $_GET : app_body();
    $plugin = PluginManager::lookup((int) mg_s($in, 'id'));
    if (!$plugin || $plugin->isDefunct()) app_json(array('error' => 'item', 'message' => sprintf(__('%s: Unknown or invalid ID.'), __('Plugin'))), 404);
    $xid = (int) mg_s($in, 'xid');
    $inst = $xid ? $plugin->getInstance($xid) : null;
    if ($xid && !$inst) app_json(array('error' => 'item', 'message' => sprintf(__('%s: Unknown or invalid ID.'), __('Plugin Instance'))), 404);
    if ($route === 'manageplugininstance') {
        $form = $inst ? $inst->getForm() : $plugin->getConfigForm($plugin->getNewInstanceDefaults($_GET));
        $fields = array(
            array('k' => 'name', 'label' => __('Name'), 'type' => 'text', 'tab' => 'instance'),
            array('k' => 'isactive', 'label' => __('Status'), 'type' => 'select', 'tab' => 'instance', 'num' => true, 'options' => array(array('id' => 1, 'name' => __('Enabled')), array('id' => 0, 'name' => __('Disabled')))),
            array('k' => 'notes', 'label' => __('Internal Notes'), 'type' => 'textarea', 'tab' => 'instance', 'help' => __('Instance description and notes')));
        $values = array('name' => $inst ? (string) $inst->getName() : '', 'isactive' => $inst ? ($inst->isEnabled() ? 1 : 0) : 1, 'notes' => $inst ? (string) $inst->notes : '');
        foreach (fb_fields($form, 'config') as $f) $fields[] = $f;
        $values += fb_values($form, $inst ? (array) $inst->getConfiguration() : array());
        app_json(array('isNew' => !$inst, 'title' => $inst ? __('Update Instance') : __('Add New Instance'), 'fields' => $fields, 'values' => $values, 'tabs' => array(array('instance', __('Instance')), array('config', __('Config'))),
            'plugin' => array('id' => (int) $plugin->getId(), 'name' => (string) $plugin->getName()), 'csrf' => $ost->getCSRFToken()));
    }
    if ($_SERVER['REQUEST_METHOD'] !== 'POST') app_json(array('error' => 'method', 'message' => 'POST required'), 405);
    if ($route === 'managepluginsaveinstance') {
        // the configuration form reads the request itself and numbers its fields as it is built: build it now, from the request,
        // read the field numbers (for the check boxes) from that very form, then hand it the finished data
        $_POST = (array) $in;
        if ($inst) $form = $inst->getForm();
        else $form = $plugin->getConfigForm();
        $vars = fb_source($form, $in, $inst ? (array) $inst->getConfiguration() : array()) + array('name' => mg_s($in, 'name'), 'isactive' => (int) mg_s($in, 'isactive'), 'notes' => mg_s($in, 'notes'));
        $form->data($vars);
        $_POST = $vars;
        $errors = array();
        if ($inst) { $ok = $inst->update($vars, $errors); $form2 = $inst->getForm(); }
        else { $ok = $plugin->addInstance($vars, $errors); $form2 = $plugin->getConfigForm(); }
        if (!$ok) {
            $errors += fb_errors($form2);
            if (!isset($errors['err'])) $errors['err'] = sprintf(__('Unable to %s %s.'), $inst ? __('update') : __('add'), __('Plugin Instance'));
            app_json(array('error' => 'invalid', 'message' => $errors['err'], 'errors' => (object) $errors), 422);
        }
        PluginManager::clearCache();
        app_json(array('ok' => true, 'id' => (int) $plugin->getId(), 'message' => sprintf('%s %s', __('Instance'), __('Updated Successfully'))));
    }
    // mass actions on instances
    $ids = mg_ids($in);
    $act = strtolower(mg_s($in, 'action'));
    $q = $plugin->instances->filter(array('id__in' => $ids));
    $flag = PluginInstance::FLAG_ENABLED;
    if ($act === 'enable') $q->update(array('flags' => SqlExpression::bitor(new SqlField('flags'), $flag)));
    elseif ($act === 'disable') $q->update(array('flags' => SqlExpression::bitand(new SqlField('flags'), ~$flag)));
    elseif ($act === 'delete') foreach ($q as $i) $i->delete();
    else app_json(array('error' => 'invalid', 'message' => __('Unknown Action')), 422);
    PluginManager::clearCache();
    app_json(array('ok' => true, 'message' => __('Successfully updated')));
}

/* ---- schedules: entries and the diagnostic ---- */
if ($route === 'managescheduleentry' || $route === 'managesaveentry' || $route === 'managescheduleentries' || $route === 'managediagnostic') {
    $in = $route === 'managesaveentry' || $route === 'managescheduleentries' ? app_body() : $_GET;
    if (in_array($route, array('managesaveentry', 'managescheduleentries')) && $_SERVER['REQUEST_METHOD'] !== 'POST') app_json(array('error' => 'method', 'message' => 'Wrong method'), 405);
    $sch = Schedule::lookup((int) mg_s($in, 'id'));
    if (!$sch) app_json(array('error' => 'item', 'message' => sprintf(__('%s: Unknown or invalid ID.'), __('Schedule'))), 404);
    $eid = (int) mg_s($in, 'xid'); $e = null;
    if ($eid && (!($e = ScheduleEntry::lookup($eid)) || $e->getScheduleId() != $sch->getId())) app_json(array('error' => 'item', 'message' => __('Unknown Entry')), 404);
    if ($route === 'managescheduleentry') {
        $v = $e ? sc_entry_values($e) : array('name' => '', 'repeats' => 'weekly', 'starts_on' => date('Y-m-d'), 'starts_at' => $sch->isBusinessHours() ? '08:00' : '00:00', 'ends_at' => $sch->isBusinessHours() ? '17:00' : '23:59', 'allday' => !$sch->isBusinessHours(),
            'stops_on' => '', 'weekly_day' => '', 'monthly' => 'day', 'monthly_day' => '', 'yearly' => 'date', 'yearly_month' => '', 'yearly_day' => '');
        app_json(array('isNew' => !$e, 'title' => $e ? $e->getName() : __('Add New Entry'), 'tabs' => null, 'fields' => sc_entry_fields($sch->getTimezone(), !$sch->isBusinessHours()), 'values' => $v,
            'note' => sprintf(__('All times are in %s timezone'), $sch->getTimezone() ?: __('Floating')), 'csrf' => $ost->getCSRFToken()));
    }
    if ($route === 'managesaveentry') {
        $errors = array();
        if (!($vars = sc_entry_process($sch, $in, $eid, $errors))) {
            if (isset($errors['error'])) { $errors['err'] = $errors['error']; unset($errors['error']); }
            app_json(array('error' => 'invalid', 'message' => isset($errors['err']) ? $errors['err'] : __('Correct any errors below and try again.'), 'errors' => (object) $errors), 422);
        }
        if ($e) { foreach ($vars as $k => $val) $e->set($k, $val); $ok = $e->save(); }
        else { $vars['schedule_id'] = $sch->getId(); $e = ScheduleEntry::create($vars); $ok = (bool) $e; }
        if (!$ok) app_json(array('error' => 'invalid', 'message' => sprintf(__('Unable to update %s.'), __('this schedule'))), 422);
        app_json(array('ok' => true, 'id' => (int) $sch->getId(), 'message' => sprintf(__('Successfully updated %s.'), $sch->getName())));
    }
    if ($route === 'managescheduleentries') {
        $ids = mg_ids($in);
        $n = $sch->entries->filter(array('id__in' => $ids))->delete();
        app_json(array('ok' => true, 'count' => (int) $n));
    }
    // the diagnostic: the working hours counted from a moment
    if (!$sch->isBusinessHours()) app_json(array('error' => 'item', 'message' => __('No such schedule')), 404);
    $bh = BusinessHoursSchedule::lookup($sch->getId());
    $when = trim(str_replace('T', ' ', mg_s($in, 'date'))); $hours = mg_s($in, 'hours');
    $errors = array();
    $dt = null;
    try { $dt = $when !== '' ? new DateTime($when, $bh->getDatetimeZone()) : null; } catch (Exception $x) { }
    if (!$dt) $errors['date'] = __('Valid Start Date required');
    if (!is_numeric($hours) || $hours < 0) $errors['hours'] = __('Enter a valid number');
    if ($errors) app_json(array('error' => 'invalid', 'message' => __('Correct any errors below and try again.'), 'errors' => (object) $errors), 422);
    $timeline = array();
    $bh->addWorkingHours($dt, (float) $hours, $timeline);
    app_json(array('timeline' => array_map(function ($l) { return html_entity_decode(strip_tags((string) $l), ENT_QUOTES, 'UTF-8'); }, array_values($timeline))));
}

/* ---- the settings of one field (forms and list properties), the items of a list ---- */
if (in_array($route, array('managefieldconfig', 'managesavefieldconfig', 'managelistitems', 'managelistitem', 'managesavelistitem', 'managelistitemsmass', 'managelistimport'))) {
    $post = !in_array($route, array('managefieldconfig', 'managelistitems', 'managelistitem'));
    if ($post && $_SERVER['REQUEST_METHOD'] !== 'POST') app_json(array('error' => 'method', 'message' => 'POST required'), 405);
    $in = $post ? app_body() : $_GET;
    $xid = (int) mg_s($in, 'xid');
    if ($route === 'managefieldconfig' || $route === 'managesavefieldconfig') {
        $field = DynamicFormField::lookup($xid);
        if (!$field) app_json(array('error' => 'item', 'message' => __('No such field')), 404);
        $flagmap = array('enabled' => DynamicFormField::FLAG_ENABLED, 'cview' => DynamicFormField::FLAG_CLIENT_VIEW, 'aview' => DynamicFormField::FLAG_AGENT_VIEW, 'creq' => DynamicFormField::FLAG_CLIENT_REQUIRED, 'areq' => DynamicFormField::FLAG_AGENT_REQUIRED,
            'cedit' => DynamicFormField::FLAG_CLIENT_EDIT, 'aedit' => DynamicFormField::FLAG_AGENT_EDIT, 'close' => DynamicFormField::FLAG_CLOSE_REQUIRED);
        $cf = $field->getConfigurationForm();
        if ($route === 'managesavefieldconfig') {
            $DFF = 'DynamicFormField';
            $mask = $DFF::MASK_MASK_ALL;
            if ($field->isPrivacyForced()) $mask |= $DFF::FLAG_CLIENT_VIEW | $DFF::FLAG_AGENT_VIEW;
            if ($field->isRequirementForced()) $mask |= $DFF::FLAG_CLIENT_REQUIRED | $DFF::FLAG_AGENT_REQUIRED;
            if ($field->hasFlag($DFF::FLAG_MASK_DISABLE)) $mask |= $DFF::FLAG_ENABLED;
            $keep = $field->flags & $mask; $flags = 0;
            foreach ($flagmap as $k => $bit) if (mg_b($in, 'f_' . $k)) $flags |= $bit;
            $field->flags = $flags | $keep;
            $vars = fb_source($cf, $in);
            $cf->data($vars);
            $errors = array();
            if (!$field->setConfiguration($vars, $errors)) {
                $errors = fb_errors($cf);
                app_json(array('error' => 'invalid', 'message' => __('Correct any errors below and try again.'), 'errors' => (object) $errors), 422);
            }
            $field->save();
            app_json(array('ok' => true, 'id' => (int) $field->get('form_id'), 'message' => __('Field successfully updated')));
        }
        $impl = $field->getImpl();
        $fields = fb_fields($cf, 'setup'); $values = fb_values($cf);
        $mk = function ($k, $label, $text, $disabled) { return array('k' => 'f_' . $k, 'label' => $label, 'type' => 'check', 'text' => $text, 'disabled' => (bool) $disabled, 'tab' => 'settings'); };
        $fields[] = $mk('enabled', __('Enabled'), __('Enabled'), $field->hasFlag(DynamicFormField::FLAG_MASK_DISABLE));
        $fields[] = $mk('cview', __('Visible'), __('For EndUsers'), $field->isPrivacyForced());
        $fields[] = $mk('aview', '', __('For Agents'), $field->isPrivacyForced());
        if ($impl->hasData()) {
            $fields[] = $mk('creq', __('Required'), __('For EndUsers'), $field->isRequirementForced());
            $fields[] = $mk('areq', '', __('For Agents'), $field->isRequirementForced());
            $fields[] = $mk('cedit', __('Editable'), __('For EndUsers'), false);
            $fields[] = $mk('aedit', '', __('For Agents'), false);
            if (in_array($field->get('form')->get('type'), array('G', 'T', 'A')))
                $fields[] = $mk('close', __('Data Integrity'), __('Require entry to close a thread'), false);
        }
        foreach ($flagmap as $k => $bit) $values['f_' . $k] = (bool) $field->hasFlag($bit);
        app_json(array('isNew' => false, 'title' => __('Field Configuration') . ' — ' . $field->get('label'), 'tabs' => array(array('setup', __('Field Setup')), array('settings', __('Settings'))), 'fields' => $fields, 'values' => $values, 'csrf' => $ost->getCSRFToken()));
    }

    $list = DynamicList::lookup((int) mg_s($in, 'id'));
    if (!$list || !($list = CustomListHandler::forList($list))) app_json(array('error' => 'item', 'message' => sprintf(__('%s: Unknown or invalid ID.'), __('custom list'))), 404);
    $item = null;
    if ($xid && !($item = $list->getItem($xid))) app_json(array('error' => 'item', 'message' => __('No such list item')), 404);

    if ($route === 'managelistitems') {
        $per = max(1, (int) $cfg->getPageSize());
        $q = $list->getAllItems();
        $count = $q->count();
        $pages = max(1, (int) ceil($count / $per));
        $p = min($pages, max(1, (int) mg_s($in, 'p')));
        $q->limit($per)->offset(($p - 1) * $per);
        $props = $list->getSummaryFields();
        $rows = array();
        foreach ($q as $it) {
            $cfg2 = $it->getConfiguration();
            $cols = array();
            foreach ($props as $pf) { $v = isset($cfg2[$pf->get('id')]) ? $cfg2[$pf->get('id')] : ''; $cols[] = is_scalar($v) ? (string) $v : ''; }
            $rows[] = array('id' => (int) $it->getId(), 'value' => (string) $it->getValue(), 'abbrev' => (string) $it->getAbbrev(), 'enabled' => (bool) $it->isEnabled(), 'sort' => (int) $it->getSortOrder(), 'props' => $cols, 'deletable' => (bool) $it->isDeletable());
        }
        $heads = array(); foreach ($props as $pf) $heads[] = (string) $pf->get('label');
        app_json(array('rows' => $rows, 'heads' => $heads, 'total' => (int) $count, 'page' => $p, 'pages' => $pages));
    }
    if ($route === 'managelistitem') {
        $it = $item ?: new DynamicListItem(array('list_id' => $list->getId(), 'status' => 1));
        $fields = array(array('k' => 'value', 'label' => __('Value'), 'type' => 'text'));
        $values = array('value' => $item ? (string) $item->getValue() : '', 'extra' => $item ? (string) $item->getAbbrev() : '');
        if ($list->hasAbbrev()) $fields[] = array('k' => 'extra', 'label' => __('Abbreviation'), 'type' => 'text');
        $cf = $it->getConfigurationForm();
        if ($cf) { $fields = array_merge($fields, fb_prefix(fb_fields($cf), 'p_')); foreach (fb_values($cf) as $k => $v) $values['p_' . $k] = $v; }
        app_json(array('isNew' => !$item, 'title' => $item ? $item->getValue() : sprintf(__('%s — Add New Item'), $list->getName()), 'tabs' => null, 'fields' => $fields, 'values' => $values, 'csrf' => $ost->getCSRFToken()));
    }
    if ($route === 'managesavelistitem') {
        $errors = array();
        $value = trim(mg_s($in, 'value'));
        if ($value === '') $errors['value'] = __('Value required');
        elseif (($dup = $list->getItem($value)) && (!$item || $dup->getId() != $item->getId())) $errors['value'] = __('Value already in use');
        if (!$item && !$list->allowAdd()) $errors['value'] = __('Access Denied');
        if ($errors) app_json(array('error' => 'invalid', 'message' => __('Correct any errors below and try again.'), 'errors' => (object) $errors), 422);
        if (!$item) {
            $item = $list->addItem(array('value' => $value, 'extra' => $list->hasAbbrev() ? mg_s($in, 'extra') : '', 'sort' => 0), $errors);
            if (!$item) app_json(array('error' => 'invalid', 'message' => sprintf(__('Unable to add %s.'), __('this custom list'))), 422);
        } elseif (!$item->update(array('value' => $value, 'abbrev' => $list->hasAbbrev() ? mg_s($in, 'extra') : '', 'sort' => $item->getSortOrder()), $errors)) {
            app_json(array('error' => 'invalid', 'message' => __('Correct any errors below and try again.'), 'errors' => (object) $errors), 422);
        }
        $cf = $item->getConfigurationForm();
        if ($cf && count($cf->getFields())) {
            // property forms read the request itself: name the fields once, then build the form again from a request that holds them
            $vars = fb_source($cf, fb_unprefix($in, 'p_'));
            $_POST = $vars;
            $item = $list->getItem((int) $item->getId());
            $cf = $item->getConfigurationForm();
            // what was stored must not win over what was sent
            $sent = fb_unprefix($in, 'p_');
            foreach ($cf->getFields() as $pf) {
                $pk = fb_key($pf); $pt = fb_type($pf);
                $pf->_clean = null;
                $pf->value = $pt === 'check' ? !empty($sent[$pk]) : (isset($sent[$pk]) && is_scalar($sent[$pk]) ? (string) $sent[$pk] : null);
            }
            if (!$item->setConfiguration($vars, $errors)) {
                $errs = array(); foreach (fb_errors($cf) as $k => $m) $errs['p_' . $k] = $m;
                app_json(array('error' => 'invalid', 'message' => __('Correct any errors below and try again.'), 'errors' => (object) $errs), 422);
            }
        }
        app_json(array('ok' => true, 'id' => (int) $list->getId(), 'message' => sprintf(__('Successfully updated %s.'), __('this custom list'))));
    }
    if ($route === 'managelistitemsmass') {
        $act = mg_s($in, 'action'); $n = 0;
        if ($act === 'sort') {
            foreach ((array) (isset($in['sorts']) ? $in['sorts'] : array()) as $iid => $so) if (is_numeric($iid) && is_numeric($so) && ($it = $list->getItem((int) $iid))) { $it->sort = (int) $so; $it->save(); $n++; }
            app_json(array('ok' => true, 'count' => $n));
        }
        $ids = mg_ids($in);
        foreach ($ids as $iid) {
            if (!($it = $list->getItem((int) $iid))) continue;
            if ($act === 'enable') { $it->enable(); $it->save(); $n++; }
            elseif ($act === 'disable') { $it->disable(); $it->save(); $n++; }
            elseif ($act === 'delete' && $it->isDeletable()) { $it->delete(); $n++; }
        }
        app_json(array('ok' => true, 'count' => $n));
    }
    // import: a file or pasted lines
    $stuff = null;
    if (!empty($_FILES['files']['tmp_name'][0])) $stuff = array('tmp_name' => $_FILES['files']['tmp_name'][0], 'error' => $_FILES['files']['error'][0]);
    elseif (mg_s($in, 'pasted') !== '') $stuff = mg_s($in, 'pasted');
    $status = $stuff ? $list->importFromPost($stuff) : __('Unable to parse submitted items');
    if (is_numeric($status) && $status) app_json(array('ok' => true, 'count' => (int) $status, 'message' => sprintf(__('Successfully imported %1$d %2$s'), $status, _N('list item', 'list items', $status))));
    app_json(array('error' => 'invalid', 'message' => is_string($status) ? $status : __('Unable to parse submitted items')), 422);
}

if ($route === 'manageemailtoken') {
    if ($_SERVER['REQUEST_METHOD'] !== 'POST') app_json(array('error' => 'method', 'message' => 'POST required'), 405);
    $in = app_body();
    $email = Email::lookup((int) mg_s($in, 'id'));
    $account = $email ? $email->getAuthAccount(mg_s($in, 'type')) : null;
    if (!$account) app_json(array('error' => 'item', 'message' => sprintf(__('%s: Unknown or invalid ID.'), __('email'))), 404);
    if (!$account->destroyConfig()) app_json(array('error' => 'invalid', 'message' => 'Unable to delete token.'), 422);
    app_json(array('ok' => true, 'message' => __('Token Deleted Successfully.')));
}
// ---- one message template of a set (subject and body); a template the set does not have yet starts from the stock one
if ($route === 'managetemplate' || $route === 'managesavetemplate') {
    require_once(INCLUDE_DIR.'class.template.php');
    $in = $route === 'managesavetemplate' ? app_body() : $_GET;
    $set = EmailTemplateGroup::lookup((int) mg_s($in, 'id'));
    $code = mg_s($in, 'code');
    if (!$set || !isset(EmailTemplateGroup::$all_names[$code])) app_json(array('error' => 'item', 'message' => sprintf(__('%s: Unknown or invalid'), __('message template'))), 404);
    $desc = EmailTemplateGroup::$all_names[$code];
    $impl = $set->getTemplates();
    $tpl = isset($impl[$code]) ? $impl[$code] : null;
    if ($route === 'managetemplate') {
        $src = $tpl ?: @$set->getMsgTemplate($code);
        $invalid = $tpl ? array_unique($tpl->getInvalidVariableUsage()) : array();
        app_json(array('isNew' => false, 'title' => (string) __($desc['name']), 'note' => $invalid ? sprintf(__('Some variables may not be a valid for this context. Please check for spelling errors and correct usage for %s.'), __('this template')) . ' ' . implode(', ', $invalid) : (string) __($desc['desc']),
            'fields' => array(array('k' => 'subject', 'label' => __('Email Subject and Body'), 'type' => 'text'), array('k' => 'body', 'label' => __('Body'), 'type' => 'rich')),
            'values' => array('name' => (string) __($desc['name']), 'subject' => $src ? (string) $src->getSubject() : '', 'body' => $src ? (string) Format::viewableImages($tpl ? $tpl->getBodyWithImages() : $src->getBody()) : ''),
            'extra' => array('setName' => (string) $set->getName(), 'setId' => (int) $set->getId()), 'csrf' => $ost->getCSRFToken()));
    }
    if ($_SERVER['REQUEST_METHOD'] !== 'POST') app_json(array('error' => 'method', 'message' => 'POST required'), 405);
    $errors = array();
    $vars = array('subject' => mg_s($in, 'subject'), 'body' => mg_s($in, 'body'));
    if ($tpl) {
        $ok = $tpl->update($vars, $errors);
        if ($ok) Draft::deleteForNamespace('tpl.' . $tpl->getCodeName() . '.' . $tpl->getTplId());
    } else {
        $ok = EmailTemplate::add($vars + array('tpl_id' => $set->getId(), 'code_name' => $code), $errors);
        if ($ok) Draft::deleteForNamespace('tpl.' . $ok->getCodeName() . $ok->getTplId(), $thisstaff->getId());
    }
    if (!$ok) { if (!$errors) $errors['err'] = sprintf(__('Unable to update %s.'), __('this message template')); app_json(array('error' => 'invalid', 'message' => isset($errors['err']) ? $errors['err'] : sprintf('%s %s', sprintf(__('Unable to update %s.'), __('this message template')), __('Correct any errors below and try again.')), 'errors' => (object) $errors), 422); }
    app_json(array('ok' => true, 'id' => (int) $set->getId(), 'message' => sprintf(__('Successfully updated %s.'), __('this message template'))));
}

// ---- the sign-in settings of an email's mailbox or SMTP account (basic or OAuth2)
if ($route === 'manageemailauth' || $route === 'managesaveemailauth') {
    if ($_SERVER['REQUEST_METHOD'] !== 'POST') app_json(array('error' => 'method', 'message' => 'POST required'), 405);
    $in = app_body();
    $email = Email::lookup((int) mg_s($in, 'id'));
    // the settings typed on the page but not saved yet (host, port, protocol) count too, as in the classic dialog
    if ($email && isset($in['form']) && is_array($in['form'])) {
        $stash = array(); foreach ($in['form'] as $k => $x) if (is_scalar($x) && preg_match('/^(mailbox|smtp)_/', $k)) $stash[$k] = (string) $x;
        $email->stashFormData($stash);
        $email = Email::lookup((int) mg_s($in, 'id'));
    }
    $account = $email ? $email->getAuthAccount(mg_s($in, 'type')) : null;
    $auth = mg_s($in, 'auth');
    $form = $account && $auth ? $account->getAuthConfigForm($auth, $route === 'managesaveemailauth' ? false : false) : null;
    if (!$form) app_json(array('error' => 'item', 'message' => sprintf(__('%s: Unknown or invalid ID.'), __('email'))), 404);
    if ($route === 'manageemailauth')
        app_json(array('title' => (string) (Email::getSupportedSMTPAuthTypes()[$auth] ?? $auth), 'notice' => (string) ($form->getNotice() ?: ''), 'fields' => array_map(function ($f) { if ($f['k'] === 'passwd') $f['type'] = 'password'; return $f; }, fb_fields($form)), 'values' => fb_values($form), 'csrf' => $ost->getCSRFToken()));
    $errors = array();
    $src = fb_source($form, isset($in['values']) && is_array($in['values']) ? $in['values'] : array());
    // an empty password box keeps the stored one
    if (isset($src['passwd']) && $src['passwd'] === '') unset($src['passwd']);
    $_POST = $src;
    $account = Email::lookup((int) mg_s($in, 'id'))->getAuthAccount(mg_s($in, 'type'));
    $form = $account->getAuthConfigForm($auth, $src);
    if (!$account->saveAuth($auth, $form, $errors)) {
        $fe = fb_errors($form);
        if (!$fe && !$errors) $errors['err'] = __('Correct any errors below and try again.');
        app_json(array('error' => 'invalid', 'message' => isset($errors['err']) ? $errors['err'] : __('Correct any errors below and try again.'), 'errors' => (object) array_merge($fe, $errors)), 422);
    }
    $go = ($account->isOAuthAuth() && $account->shouldAuthorize()) ? sprintf('emails.php?id=%d&do=autho&bk=%s', $account->getEmailId(), $account->getBkId()) : '';
    app_json(array('ok' => true, 'message' => __('Successfully Updated Credentials.'), 'redirect' => $go));
}

if (strpos($route, 'managequeue') === 0 && $route !== 'managequeue') qe_route($route);
if ($route === 'managelogoupload' || $route === 'managelogodelete') st_logo_route($route);

$R = mg_res(isset($_GET['res']) ? (string) $_GET['res'] : '');
$one = $R['one']; $many = $R['many'];
$pick = function ($count) use ($one, $many) { return _N($one, $many, $count); };

if ($route === 'managelist') {
    $sort = isset($_GET['sort']) && isset($R['sorts'][strtolower($_GET['sort'])]) ? strtolower($_GET['sort']) : $R['defsort'];
    $dir = isset($_GET['order']) && strtoupper($_GET['order']) === 'DESC' ? 'DESC' : 'ASC';
    $per = max(1, (int) $cfg->getPageSize());
    if (!isset($R['all']) && !isset($R['sql']) && !isset($R['query']))
        app_json(array('error' => 'route', 'message' => 'This resource has no list'), 404);
    if (isset($R['all'])) {
        $all = $R['all'](); $count = count($all);
    } elseif (isset($R['sql'])) {
        $count = db_count('SELECT COUNT(*) FROM ' . $R['sql']['table']);
    } else {
        $q = $R['query']();
        $count = $q->count();
    }
    $pages = max(1, (int) ceil($count / $per));
    $p = min($pages, isset($_GET['p']) && is_numeric($_GET['p']) ? max(1, (int) $_GET['p']) : 1);
    $rows = array();
    if (isset($R['all'])) {
        foreach (array_slice($all, ($p - 1) * $per, $per) as $o) $rows[] = $R['row']($o);
    } elseif (isset($R['sql'])) {
        $res = db_query('SELECT ' . $R['sql']['cols'] . ' FROM ' . $R['sql']['table'] . ' ORDER BY ' . $R['sorts'][$sort] . ' ' . $dir . ' LIMIT ' . (($p - 1) * $per) . ',' . $per);
        while ($res && ($r = db_fetch_array($res))) $rows[] = $R['row']($r);
    } else {
        $q->order_by(($dir === 'DESC' ? '-' : '') . $R['sorts'][$sort])->limit($per)->offset(($p - 1) * $per);
        foreach ($q as $o) $rows[] = $R['row']($o);
    }
    $cols = array(); foreach ($R['cols'] as $c) $cols[] = array('k' => $c[0], 'label' => $c[1], 'sort' => isset($c[2]) ? $c[2] : '');
    $acts = array(); foreach ($R['acts'] as $a) $acts[] = array('id' => $a[0], 'label' => $a[1], 'danger' => !empty($a[2]), 'ask' => isset($a[3]) ? $a[3] : '');
    app_json(array('title' => $R['title'], 'add' => $R['add'], 'cols' => $cols, 'acts' => $acts, 'rows' => $rows, 'total' => (int) $count, 'page' => $p, 'pages' => $pages, 'sort' => $sort, 'order' => $dir, 'available' => isset($R['available']) ? $R['available']() : null, 'csrf' => $ost->getCSRFToken()));
}

if ($route === 'manageitem') {
    $id = isset($_GET['id']) ? (int) $_GET['id'] : 0;
    $o = null;
    if ($id && !($o = $R['lookup']($id))) app_json(array('error' => 'item', 'message' => sprintf(__('%s: Unknown or invalid ID.'), $R['what'])), 404);
    $values = $R['values']($o);
    if (!$id && isset($R['clone']) && ($cid = (int) (isset($_GET['clone']) ? $_GET['clone'] : 0)) && ($cs = $R['lookup']($cid))) $values = $R['clone']($cs, $values);
    $out = array('isNew' => !$id && empty($R['single']), 'title' => $id ? $R['what'] : $R['add'], 'tabs' => isset($R['tabs']) ? ($R['tabs'] instanceof Closure ? $R['tabs']($o) : $R['tabs']) : null, 'fields' => $R['fields']($o), 'values' => $values, 'csrf' => $ost->getCSRFToken());
    if (isset($R['extra'])) $out['extra'] = $R['extra']($o);
    app_json($out);
}

if ($route === 'managesave') {
    if ($_SERVER['REQUEST_METHOD'] !== 'POST') app_json(array('error' => 'method', 'message' => 'POST required'), 405);
    $in = app_body();
    $id = !empty($in['id']) ? (int) $in['id'] : 0;
    $o = null;
    if ($id && !($o = $R['lookup']($id))) app_json(array('error' => 'item', 'message' => sprintf(__('%s: Unknown or invalid ID.'), $R['what'])), 404);
    $errors = array();
    if (!($saved = $R['save']($in, $errors, $o))) mg_fail($errors, $R['what'], $id ? 'update' : 'add');
    if (!$id && is_object($saved)) { $type = array('type' => 'created'); Signal::send('object.created', $saved, $type); }
    $sid = is_object($saved) ? (int) $saved->getId() : (int) $saved;
    if (isset($R['done'])) app_json(array('ok' => true, 'id' => 0, 'message' => $R['done'] instanceof Closure ? $R['done']($in) : sprintf(__('Test email sent successfully to <%s>'), mg_s($in, 'email'))));
    app_json(array('ok' => true, 'id' => $sid, 'message' => $id ? sprintf(__('Successfully updated %s.'), $R['what']) : sprintf(__('Successfully added %s.'), $R['what'])) + (API::$lastSecret && !$id && ($_GET['res'] ?? '') === 'apikey' ? array('secret' => API::$lastSecret) : array()));
}

// a new key in place of the old one: the key is shown in the answer, once
if ($route === 'manageapikeyrotate') {
    if ($_SERVER['REQUEST_METHOD'] !== 'POST') app_json(array('error' => 'method', 'message' => 'POST required'), 405);
    $in = app_body();
    if (!($k = API::lookup((int) ($in['id'] ?? 0)))) app_json(array('error' => 'item', 'message' => sprintf(__('%s: Unknown or invalid ID.'), __('this API key'))), 404);
    $grace = array('0' => 0, '1h' => 3600, '24h' => 86400, '7d' => 604800);
    $g = isset($in['grace']) && isset($grace[(string) $in['grace']]) ? $grace[(string) $in['grace']] : 0;
    if (!($secret = $k->rotate($g))) app_json(array('error' => 'save', 'message' => sprintf(__('Unable to update %s.'), __('this API key'))), 500);
    $t = array('type' => 'edited'); Signal::send('object.edited', $k, $t);
    app_json(array('ok' => true, 'secret' => $secret, 'prefix' => $k->getKeyPrefix(), 'until' => $k->getOldKeyUntil() ? (string) Format::datetime($k->getOldKeyUntil()) : ''));
}

if ($route === 'managemass') {
    if ($_SERVER['REQUEST_METHOD'] !== 'POST') app_json(array('error' => 'method', 'message' => 'POST required'), 405);
    $in = app_body();
    $ids = mg_ids($in);
    $act = strtolower(mg_s($in, 'action'));
    $label = $pick(count($ids));
    $n = 0;
    if ($act === 'enable') app_json(mg_msg(count($ids), (int) $R['enable']($ids), $label, 'enabled'));
    if ($act === 'disable') app_json(mg_msg(count($ids), (int) $R['disable']($ids), $label, 'disabled'));
    if ($act === 'archive' && isset($R['archive'])) app_json(mg_msg(count($ids), (int) $R['archive']($ids), $label, 'archived'));
    if ($act === 'delete') {
        foreach ($ids as $i) if (($o = $R['lookup']($i)) && $R['delete']($o)) $n++;
        app_json(mg_msg(count($ids), $n, $label, 'deleted'));
    }
    app_json(array('error' => 'invalid', 'message' => __('Unknown action')), 422);
}

app_json(array('error' => 'route', 'message' => 'Unknown route'), 404);
