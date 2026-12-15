import datetime
import itertools

from django.conf import settings
from django.utils import timezone
from django.utils.translation import ngettext, gettext_lazy as _


def make_aware_if_tz(dt: timezone.datetime) -> timezone.datetime:
    if settings.USE_TZ and timezone.is_naive(dt):
        return timezone.make_aware(dt, timezone=datetime.timezone.utc)
    return dt


class PeriodUnit(object):
    MILLISECOND = 1
    SECOND = 2
    MINUTE = 3
    HOUR = 4
    DAY = 5
    WEEK = 6
    MONTH = 7
    YEAR = 8

    unit_names = {
        MILLISECOND:
            _('millisecond'),
        SECOND:
            _('second'),
        MINUTE:
            _('minute'),
        HOUR:
            _('hour'),
        DAY:
            _('day'),
        WEEK:
            _('week'),
        MONTH:
            _('month'),
        YEAR:
            _('year'),
    }


class Period(object):
    def __init__(self, units, length=1):
        self.units = units
        self.length = length

    def __str__(self):
        if self.length == 1:
            return str(PeriodUnit.unit_names[self.units])

        if self.units == PeriodUnit.MILLISECOND:
            tpl = ngettext('{} millisecond', u'{} milliseconds', self.length)
        elif self.units == PeriodUnit.SECOND:
            tpl = ngettext('{} second', u'{} seconds', self.length)
        elif self.units == PeriodUnit.MINUTE:
            tpl = ngettext('{} minute', u'{} minutes', self.length)
        elif self.units == PeriodUnit.HOUR:
            tpl = ngettext('{} hour', u'{} hours', self.length)
        elif self.units == PeriodUnit.DAY:
            tpl = ngettext('{} day', u'{} days', self.length)
        elif self.units == PeriodUnit.WEEK:
            tpl = ngettext('{} week', u'{} weeks', self.length)
        elif self.units == PeriodUnit.MONTH:
            tpl = ngettext('{} month', u'{} monthes', self.length)
        elif self.units == PeriodUnit.YEAR:
            tpl = ngettext('{} year', u'{} years', self.length)
        else:
            raise NotImplementedError('Unknown period units')
        return tpl.format(self.length)

    def to_timedelta(self, pivot=None, forward=True):
        import calendar

        if self.units == PeriodUnit.MILLISECOND:
            return datetime.timedelta(milliseconds=self.length)

        if self.units == PeriodUnit.SECOND:
            return datetime.timedelta(seconds=self.length)

        if self.units == PeriodUnit.MINUTE:
            return datetime.timedelta(minutes=self.length)

        if self.units == PeriodUnit.HOUR:
            return datetime.timedelta(hours=self.length)

        if self.units == PeriodUnit.DAY:
            return datetime.timedelta(days=self.length)

        if self.units == PeriodUnit.WEEK:
            return datetime.timedelta(days=self.length * 7)

        if self.units == PeriodUnit.MONTH:
            if pivot is None:
                days = int(round(self.length * 30.5))
                return datetime.timedelta(days=days)
            else:
                cursor = pivot
                days = 0
                for __ in itertools.repeat(None, self.length):
                    __, days_in_month = calendar.monthrange(cursor.year, cursor.month)
                    days += days_in_month
                    delta = datetime.timedelta(days=days_in_month)
                    if forward:
                        cursor += delta
                    else:
                        cursor -= delta
                return datetime.timedelta(days=days)

        if self.units == PeriodUnit.YEAR:
            if pivot is None:
                days = int(round(self.length * 365.25))
                return datetime.timedelta(days=days)
            else:
                cursor = pivot
                days = 0
                for __ in itertools.repeat(None, self.length):
                    if calendar.isleap(cursor.year):
                        days_in_year = 366
                    else:
                        days_in_year = 365
                    days += days_in_year
                    delta = datetime.timedelta(days=days_in_year)
                    if forward:
                        cursor += delta
                    else:
                        cursor -= delta
                return datetime.timedelta(days=days)

        raise NotImplementedError('Unknown period units')

    def __radd__(self, other):
        if not isinstance(other, datetime.datetime):
            return NotImplemented
        return other + self.to_timedelta(other, True)

    def __rsub__(self, other):
        if not isinstance(other, datetime.datetime):
            return NotImplemented
        return other - self.to_timedelta(other, False)

    def __mul__(self, other):
        return Period(self.units, self.length * other)

    def __rmul__(self, other):
        return Period(self.units, self.length * other)

    def __imul__(self, other):
        self.length *= other
        return self

    def __eq__(self, other):
        if not isinstance(other, self.__class__):
            return NotImplemented
        return self.to_timedelta() == other.to_timedelta()
