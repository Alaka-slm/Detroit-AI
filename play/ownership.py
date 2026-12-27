"""Windows lifetime containment for child processes owned by this application."""
import win32api
import win32job
import win32con
import uuid


def bind(process):
    job=win32job.CreateJobObject(None,'Local\\Harbor-'+uuid.uuid4().hex)
    try:
        cls=win32job.JobObjectExtendedLimitInformation
        info=win32job.QueryInformationJobObject(job,cls)
        info['BasicLimitInformation']['LimitFlags'] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        win32job.SetInformationJobObject(job,cls,info)
        handle=win32api.OpenProcess(win32con.PROCESS_SET_QUOTA | win32con.PROCESS_TERMINATE, False, process.pid)
        try:
            win32job.AssignProcessToJobObject(job,handle)
        finally:
            handle.Close()
        return job
    except BaseException:
        job.Close()
        raise
