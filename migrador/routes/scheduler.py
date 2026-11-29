from flask import Blueprint
import tableauserverclient as TSC
from flask import jsonify, redirect, request
from ..core import logger
from ..auth import require_admin
from ..scheduler import _assign_ds_to_schedule, _assign_flow_to_schedule, _assign_wb_to_schedule, _ds_to_dict, _flow_to_dict, _schedule_to_dict, sched_connect, sched_ensure, sched_state

from .common import _json_error

bp = Blueprint("scheduler", __name__)

@bp.route("/scheduler")
@require_admin
def scheduler_page():
    return redirect("/")



@bp.route("/api/sched/connect", methods=["POST"])
@require_admin
def api_sched_connect():
    try:
        s = sched_connect()
        scheds = sorted(
            [_schedule_to_dict(sc) for sc in TSC.Pager(s.schedules)],
            key=lambda x: x["name"]
        )
        fls = sorted(
            [_flow_to_dict(f) for f in TSC.Pager(s.flows)],
            key=lambda x: x["name"]
        )
        dss = sorted(
            [_ds_to_dict(d) for d in TSC.Pager(s.datasources)],
            key=lambda x: x["name"]
        )
        return jsonify({
            "ok": True, "api_version": s.version,
            "schedules": scheds, "schedule_count": len(scheds),
            "flows": fls, "flow_count": len(fls),
            "datasources": dss, "datasource_count": len(dss),
        })
    except Exception as e:
        logger.exception("Error conectando scheduler")
        return _json_error(e)



@bp.route("/api/sched/disconnect", methods=["POST"])
@require_admin
def api_sched_disconnect():
    sched_state["connected"] = False
    return jsonify({"ok": True})



@bp.route("/api/sched/schedules")
@require_admin
def api_sched_list():
    try:
        s = sched_ensure()
        scheds = sorted(
            [_schedule_to_dict(sc) for sc in TSC.Pager(s.schedules)],
            key=lambda x: x["name"]
        )
        return jsonify({"ok": True, "schedules": scheds, "count": len(scheds)})
    except Exception as e:
        return _json_error(e)



@bp.route("/api/sched/tasks/<schedule_id>")
@require_admin
def api_sched_tasks(schedule_id):
    try:
        s = sched_ensure()
        tasks = []
        for t in s.schedules.get_extract_refresh_tasks(schedule_id):
            tasks.append({
                "id": getattr(t, "id", ""),
                "type": "extract",
                "priority": getattr(t, "priority", ""),
                "schedule_id": schedule_id,
            })
        return jsonify({"ok": True, "tasks": tasks, "count": len(tasks)})
    except Exception as e:
        return _json_error(e)



@bp.route("/api/sched/create", methods=["POST"])
@require_admin
def api_sched_create():
    from datetime import time as dt_time
    data = request.json
    name = data.get("name", "")
    freq = data.get("frequency", "Daily")
    hour = int(data.get("hour", 6))
    minute = int(data.get("minute", 0))
    priority = int(data.get("priority", 50))
    stype = data.get("schedule_type", "Flow")
    exec_order = data.get("execution_order", "Parallel")
    try:
        s = sched_ensure()
        start = dt_time(hour, minute)
        if freq == "Hourly":
            eh = int(data.get("end_hour", 23))
            em = int(data.get("end_minute", 0))
            iv = int(data.get("interval_value", 1))
            interval = TSC.HourlyInterval(
                start_time=start, end_time=dt_time(eh, em), interval_value=iv
            )
        elif freq == "Weekly":
            dm = {
                "Sunday": TSC.IntervalItem.Day.Sunday,
                "Monday": TSC.IntervalItem.Day.Monday,
                "Tuesday": TSC.IntervalItem.Day.Tuesday,
                "Wednesday": TSC.IntervalItem.Day.Wednesday,
                "Thursday": TSC.IntervalItem.Day.Thursday,
                "Friday": TSC.IntervalItem.Day.Friday,
                "Saturday": TSC.IntervalItem.Day.Saturday,
            }
            days = [dm[d] for d in data.get("days", []) if d in dm]
            if not days:
                days = [TSC.IntervalItem.Day.Monday]
            interval = TSC.WeeklyInterval(start, *days)
        elif freq == "Monthly":
            dom = int(data.get("day_of_month", 1))
            interval = TSC.MonthlyInterval(start_time=start, interval_value=dom)
        else:
            interval = TSC.DailyInterval(start_time=start)
        ns = TSC.ScheduleItem(name, priority, stype, exec_order, interval)
        created = s.schedules.create(ns)
        return jsonify({"ok": True, "schedule": _schedule_to_dict(created)})
    except Exception as e:
        logger.exception("Error creando schedule")
        return _json_error(e)



@bp.route("/api/sched/update", methods=["POST"])
@require_admin
def api_sched_update():
    from datetime import time as dt_time
    data = request.json
    sid = data.get("schedule_id", "")
    try:
        s = sched_ensure()
        sched = s.schedules.get_by_id(sid)
        if data.get("name"):
            sched.name = data["name"]
        if data.get("priority"):
            sched.priority = int(data["priority"])
        if data.get("state"):
            sched.state = data["state"]
        if data.get("frequency"):
            freq = data["frequency"]
            hour = int(data.get("hour", 6))
            minute = int(data.get("minute", 0))
            start = dt_time(hour, minute)
            if freq == "Hourly":
                eh = int(data.get("end_hour", 23))
                em = int(data.get("end_minute", 0))
                iv = int(data.get("interval_value", 1))
                sched.interval_item = TSC.HourlyInterval(
                    start_time=start, end_time=dt_time(eh, em), interval_value=iv
                )
            elif freq == "Weekly":
                dm = {
                    "Sunday": TSC.IntervalItem.Day.Sunday,
                    "Monday": TSC.IntervalItem.Day.Monday,
                    "Tuesday": TSC.IntervalItem.Day.Tuesday,
                    "Wednesday": TSC.IntervalItem.Day.Wednesday,
                    "Thursday": TSC.IntervalItem.Day.Thursday,
                    "Friday": TSC.IntervalItem.Day.Friday,
                    "Saturday": TSC.IntervalItem.Day.Saturday,
                }
                days = [dm[d] for d in data.get("days", []) if d in dm]
                if not days:
                    days = [TSC.IntervalItem.Day.Monday]
                sched.interval_item = TSC.WeeklyInterval(start, *days)
            elif freq == "Monthly":
                dom = int(data.get("day_of_month", 1))
                sched.interval_item = TSC.MonthlyInterval(
                    start_time=start, interval_value=dom
                )
            else:
                sched.interval_item = TSC.DailyInterval(start_time=start)
            sched.frequency = freq
        updated = s.schedules.update(sched)
        return jsonify({"ok": True, "schedule": _schedule_to_dict(updated)})
    except Exception as e:
        logger.exception("Error actualizando schedule")
        return _json_error(e)



@bp.route("/api/sched/delete", methods=["POST"])
@require_admin
def api_sched_delete():
    data = request.json
    sid = data.get("schedule_id", "")
    try:
        s = sched_ensure()
        s.schedules.delete(sid)
        return jsonify({"ok": True})
    except Exception as e:
        return _json_error(e)



@bp.route("/api/sched/assign", methods=["POST"])
@require_admin
def api_sched_assign():
    data = request.json
    sid = data.get("schedule_id", "")
    ct = data.get("content_type", "flow")
    cid = data.get("content_id", "")
    try:
        s = sched_ensure()
        if ct == "flow":
            _assign_flow_to_schedule(s, sid, cid)
        elif ct == "datasource":
            _assign_ds_to_schedule(s, sid, cid)
        elif ct == "workbook":
            _assign_wb_to_schedule(s, sid, cid)
        else:
            return jsonify({"ok": False, "error": "Tipo no soportado."}), 400
        return jsonify({"ok": True, "message": "Asignado correctamente al schedule."})
    except Exception as e:
        return _json_error(e)



@bp.route("/api/sched/run_now", methods=["POST"])
@require_admin
def api_sched_run_now():
    data = request.json
    ctype = data.get("content_type", "flow")
    cid = data.get("content_id", "")
    try:
        s = sched_ensure()
        if ctype == "flow":
            flow = s.flows.get_by_id(cid)
            job = s.flows.refresh(flow)
            return jsonify({
                "ok": True, "job_id": job.id,
                "message": f"Flujo ejecutado. Job: {job.id}"
            })
        elif ctype == "datasource":
            ds = s.datasources.get_by_id(cid)
            job = s.datasources.refresh(ds)
            return jsonify({
                "ok": True, "job_id": job.id,
                "message": f"Extracto refrescado. Job: {job.id}"
            })
        else:
            return jsonify({"ok": False, "error": "Tipo no soportado."}), 400
    except Exception as e:
        return _json_error(e)



@bp.route("/api/sched/jobs")
@require_admin
def api_sched_jobs():
    try:
        s = sched_ensure()
        jobs = []
        for j in TSC.Pager(s.jobs):
            jobs.append({
                "id": j.id,
                "type": getattr(j, "type", ""),
                "status": getattr(j, "status", ""),
                "created_at": str(getattr(j, "created_at", "")),
                "completed_at": str(getattr(j, "completed_at", "")),
                "title": getattr(j, "title", "") or "",
            })
            if len(jobs) >= 100:
                break
        return jsonify({"ok": True, "jobs": jobs, "count": len(jobs)})
    except Exception as e:
        return _json_error(e)
